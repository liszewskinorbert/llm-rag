"""Local hardware diagnostics and optional Vulkan launcher. No changes to installed drivers."""

import os
import shutil
import socket
import subprocess

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError

from knowledge import ai_providers as ai
from knowledge import radeon
from knowledge.ai_options import ollama_chat_options, ollama_embedding_options
from knowledge.local_models import model_inventory, placements
from knowledge.embedding_cache_core import valid_vector
from knowledge.models import AIConfiguration
from knowledge.ranking import cosine


def _serve(device):
    binary = shutil.which("ollama")
    if not binary:
        raise CommandError("Brak programu ollama w PATH. Zainstaluj Ollamę i otwórz nowy terminal.")
    try:
        with socket.create_connection(("127.0.0.1", 11434), timeout=1):
            raise CommandError("Port 11434 jest zajęty. Zamknij działającą Ollamę przed włączeniem Vulkan.")
    except OSError:
        pass

    # Keep driver and OS settings, without passing Django/database secrets to the child.
    keep = {
        "PATH",
        "HOME",
        "USER",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "SYSTEMROOT",
        "WINDIR",
        "TEMP",
        "TMP",
        "TMPDIR",
        "LANG",
        "LD_LIBRARY_PATH",
        "OLLAMA_MODELS",
        "XDG_CACHE_HOME",
        "XDG_RUNTIME_DIR",
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
        "VK_DRIVER_FILES",
        "VK_ICD_FILENAMES",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    env.update(
        OLLAMA_HOST="127.0.0.1:11434",
        OLLAMA_NO_CLOUD="1",
        OLLAMA_VULKAN="1",
        OLLAMA_NUM_PARALLEL="1",
        OLLAMA_MAX_LOADED_MODELS="1",
    )
    if device is not None:
        env["GGML_VK_VISIBLE_DEVICES"] = str(device)
    try:
        subprocess.run([binary, "serve"], env=env, check=True)
    except KeyboardInterrupt:
        return
    except (OSError, subprocess.CalledProcessError) as exc:
        raise CommandError("Ollama zakończyła pracę z błędem. Sprawdź komunikaty sterownika.") from exc


def _probe(key, model, params):
    # Bound diagnostic output even when normal generation is configured without a token limit.
    ai._ensure_enabled()
    payload = {"model": model, "options": params, "keep_alive": "30s"}
    if key == "embed":
        payload["input"] = ["Próba obliczeń lokalnych."]
        payload["truncate"] = False
        response = ai._ollama("/api/embed", payload)
        vectors = response.get("embeddings")
        if not isinstance(vectors, list) or len(vectors) != 1 or not valid_vector(vectors[0]):
            raise ai.AIProviderError("Model nie zwrócił wektora.")
    else:
        payload.update(
            messages=[{"role": "user", "content": "Odpowiedz tylko słowem OK."}],
            stream=False,
            options={**params, "num_predict": 24},
        )
        response = ai._ollama("/api/chat", payload)
        message = response.get("message")
        if not isinstance(message, dict) or not (message.get("content") or message.get("thinking")):
            raise ai.AIProviderError("Model nie zwrócił tekstu.")
    return response.get("_rag_cpu_retry", False)


class Command(BaseCommand):
    help = "Sprawdź profil Radeon R9 290, obliczenia OpenCL i zajętość VRAM lokalnej Ollamy."

    def add_arguments(self, parser):
        action = parser.add_mutually_exclusive_group()
        action.add_argument("--serve", action="store_true", help="Uruchom Ollamę lokalnie z obsługą Vulkan.")
        action.add_argument(
            "--probe", action="store_true", help="Sprawdź każdy model na krótkich danych testowych."
        )
        action.add_argument(
            "--benchmark", action="store_true", help="Porównaj OpenCL i CPU na sztucznych wektorach."
        )
        parser.add_argument("--device", type=int, help="Numer urządzenia Vulkan dla --serve, np. 0.")

    def handle(self, *args, **options):
        device = options["device"]
        if device is not None and (not options["serve"] or not 0 <= device <= 255):
            raise CommandError("Użyj --device z numerem 0–255 wyłącznie razem z --serve.")
        if options["serve"]:
            self.stdout.write("Uruchamiam Ollamę z Vulkan na 127.0.0.1:11434. Zatrzymasz ją przez Ctrl+C.")
            _serve(device)
            return
        if os.getenv("RAG_RADEON_OPENCL", "1").strip() != "0":
            for name in radeon.device_names():
                self.stdout.write(f"Urządzenie OpenCL · {name}")
        if not radeon.enabled():
            message = "Aby włączyć profil, wpisz RAG_GPU_PROFILE=r9_290 w .env i zrestartuj Django."
            if options["probe"] or options["benchmark"]:
                raise CommandError(message)
            self.stdout.write(message)
            return

        self.stdout.write("Profil Radeon R9 290")
        state = radeon.opencl_status()
        if state["active"]:
            self.stdout.write(
                self.style.SUCCESS(f"Test OpenCL OK · {state['detail']} · próg {state['min_pairs']} par")
            )
        else:
            self.stdout.write(self.style.WARNING(f"Porównywanie wektorów na CPU. {state['detail']}"))

        if options["benchmark"]:
            if not state["active"]:
                raise CommandError("Pomiar wymaga aktywnego OpenCL na karcie AMD.")
            try:
                cpu, gpu, error = radeon.benchmark(cosine)
            except Exception:
                raise CommandError(
                    "Wynik testu OpenCL jest niewiarygodny. Ustaw RAG_RADEON_OPENCL=0."
                ) from None
            self.stdout.write("256 porównań po 1024 liczby · mediana trzech prób z przesyłaniem danych")
            self.stdout.write(f"CPU {cpu:.2f} ms · OpenCL {gpu:.2f} ms · maksymalna różnica {error:.2g}")
            if cpu <= gpu:
                self.stdout.write(
                    "CPU było szybsze lub równie szybkie. Rozważ zwiększenie RAG_OPENCL_MIN_PAIRS."
                )
            return

        with ai.local_test_scope():
            try:
                inventory = model_inventory()
            except DatabaseError:
                raise CommandError(
                    "Nie można odczytać konfiguracji. Sprawdź połączenie z bazą. "
                    "Przy pierwszej instalacji wykonaj python manage.py migrate."
                ) from None
            if not inventory["connection"]:
                if options["probe"]:
                    raise CommandError(inventory["reason"])
                self.stdout.write(self.style.WARNING(inventory["reason"]))
                return
            cfg = ai.current_config()
            base = cfg.ollama_url if cfg else settings.OLLAMA_URL
            failed = False
            for key, label, params in (
                ("embed", "Indeksowanie", ollama_embedding_options(cfg)),
                ("chat", "Odpowiedzi", ollama_chat_options(cfg or AIConfiguration())),
            ):
                model = inventory[key + "_name"]
                self.stdout.write(
                    f"{label} · {model} · num_gpu={params['num_gpu']} · num_batch={params.get('num_batch', 'auto')}"
                )
                if not inventory[key]:
                    self.stderr.write(f"Brak modelu {model}. Sprawdź ollama list.")
                    failed = True
                    continue
                if options["probe"]:
                    if model.lower().endswith((":cloud", "-cloud")):
                        self.stderr.write("Test wymaga modelu lokalnego.")
                        failed = True
                        continue
                    try:
                        retried = _probe(key, model, params)
                    except ai.AIProviderError as exc:
                        self.stderr.write(f"Błąd testu. {exc}")
                        failed = True
                        continue
                    self.stdout.write("Test modelu OK" + (" po ponowieniu na CPU" if retried else ""))
                self.stdout.write(placements(base, current=model)["current"])
            if options["probe"] and failed:
                raise CommandError("Nie udało się potwierdzić pracy obu modeli. Sprawdź powyższe komunikaty.")
        self.stdout.write(
            "Dodatnia wartość VRAM potwierdza użycie GPU przez model. Nazwę karty sprawdź w logu Ollamy."
        )
