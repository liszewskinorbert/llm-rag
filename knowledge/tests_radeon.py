"""R9 290 is optional. These tests run without a GPU, an Ollama daemon or a model download."""

import io
import os
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch

import requests
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from . import ai_providers as ai
from . import local_models, radeon, ranking
from .ai_options import ollama_chat_options, ollama_embedding_options
from .models import AIConfiguration

PROFILE = {
    "RAG_GPU_PROFILE": "r9_290",
    "RAG_OLLAMA_GPU_LAYERS": "12",
    "RAG_OPENCL_MIN_PAIRS": "1",
    "RAG_RADEON_OPENCL": "1",
    "RAG_OPENCL_DEVICE": "",
}
LOCAL = "http://127.0.0.1:11434"


def response(status=200, **body):
    result = Mock(status_code=status)
    result.json.return_value = body
    if status >= 400:
        result.raise_for_status.side_effect = requests.HTTPError(response=result)
    return result


@patch.dict(os.environ, PROFILE)
class VectorTests(SimpleTestCase):
    def setUp(self):
        radeon._load.cache_clear()
        self.addCleanup(radeon._load.cache_clear)
        self.rows = [[1, 0], [0, 0], [-1, 0], [0, 1]]

    def test_device_names_and_vendor_filter(self):
        def card(name, vendor="Advanced Micro Devices, Inc.", vendor_id=0x1002):
            return SimpleNamespace(name=name, vendor=vendor, vendor_id=vendor_id)

        compatible = [
            card("Hawaii"),
            card("gfx701"),
            card("AMD Radeon R9 290"),
            card("AMD Radeon (TM) R9 200 Series"),
        ]
        other = card("AMD Radeon RX 7900")
        foreign = card("Hawaii", "Intel", 0x8086)
        devices = compatible + [other, foreign]
        self.assertEqual(radeon._select_device(devices, ""), compatible)
        self.assertEqual(radeon._select_device(devices, "rx 7900"), [other])
        self.assertEqual(radeon._select_device(devices, "hawaii"), [compatible[0]])

    def test_only_gpu_devices_and_ambiguous_match(self):
        platform = Mock()
        card = SimpleNamespace(name="Hawaii", vendor="AMD", vendor_id=4098)
        platform.get_devices.return_value = [card, card]
        cl = Mock()
        cl.get_platforms.return_value = [platform]
        with patch.dict(sys.modules, {"pyopencl": cl}), patch.object(radeon, "OpenCLRanker") as ranker:
            status = radeon.opencl_status()
            self.assertFalse(status["active"])
            self.assertIn("kilka kart", status["detail"])
            platform.get_devices.assert_called_once_with(device_type=cl.device_type.GPU)
            ranker.assert_not_called()

    def test_missing_package_and_zero_vectors_work_on_cpu(self):
        with patch.dict(sys.modules, {"pyopencl": None}):
            self.assertIn("requirements-radeon", radeon.opencl_status()["detail"])
            self.assertEqual(radeon.max_cosines([[1, 0]], self.rows, ranking.cosine), [1, 0, -1, 0])
            self.assertEqual(radeon.max_cosines([[1, 0], [0, 1]], self.rows, ranking.cosine), [1, 0, 0, 1])

    @patch.object(radeon, "_load")
    def test_no_driver_access_when_disabled_small_or_shapes_differ(self, load):
        for setting in ({"RAG_GPU_PROFILE": ""}, {"RAG_RADEON_OPENCL": "0"}, {"RAG_OPENCL_MIN_PAIRS": "5"}):
            with patch.dict(os.environ, setting):
                self.assertEqual(radeon.max_cosines([[1, 0]], self.rows, ranking.cosine), [1, 0, -1, 0])
        self.assertEqual(radeon.max_cosines([[1, 0]], [[], [1], None], ranking.cosine), [0, 0, 0])
        self.assertEqual(radeon.max_cosines([], self.rows, ranking.cosine), [0] * len(self.rows))
        self.assertEqual(radeon.max_cosines([[1]], [], ranking.cosine), [])
        load.assert_not_called()

    @patch.object(radeon, "_load")
    def test_driver_error_discards_partial_results_and_stops_retrying(self, load):
        engine = Mock()
        engine.score.side_effect = RuntimeError("PRIVATE")
        load.return_value = radeon._Runtime(engine)
        with self.assertLogs("knowledge.radeon") as log:
            for _ in range(2):
                info = {}
                self.assertEqual(
                    radeon.max_cosines([[1, 0]], self.rows, ranking.cosine, trace=info), [1, 0, -1, 0]
                )
                self.assertEqual(info["similarity_backend"], "CPU")
        self.assertNotIn("PRIVATE", str(log.output))
        engine.score.assert_called_once()
        self.assertFalse(radeon.opencl_status()["active"])

    @patch.object(radeon, "_load")
    def test_hybrid_ranking_and_query_variants_use_only_supplied_rows(self, load):
        engine = Mock(memory_mib=4096)
        engine.name = "Hawaii"
        engine.score.side_effect = [[1.0, 0.0], [0.0, 1.0]]
        load.return_value = radeon._Runtime(engine)
        chunks = [
            SimpleNamespace(
                pk=i + 1,
                document_id=1,
                document=SimpleNamespace(filename="plan.txt"),
                section_title="",
                position=i,
                vector=v,
                text="Plan naprawy serwera " + str(i),
            )
            for i, v in enumerate(([1, 0], [0, 1]))
        ]
        metrics = {}
        selected = ranking.rank_chunks(
            "plan", [1, 0], chunks, advanced=True, variant_vectors=[[0, 1]], metrics=metrics
        )
        self.assertTrue(selected)
        self.assertEqual(metrics["similarity_backend"], "OpenCL")
        self.assertIn("4096 MiB", radeon.opencl_status()["detail"])
        self.assertEqual(engine.score.call_count, 2)
        for args in engine.score.call_args_list:
            self.assertEqual(args.args[1], [c.vector for c in chunks])


@patch.dict(os.environ, PROFILE)
@override_settings(OLLAMA_URL=LOCAL, OLLAMA_EMBED_MODEL="vectors", OLLAMA_CHAT_MODEL="chat:1b")
class ProfileTests(TestCase):
    def test_profile_instructions_are_visible_to_superusers_only(self):
        for admin in (False, True):
            user = get_user_model().objects.create_user(f"tester-{admin}", is_staff=admin, is_superuser=admin)
            self.client.force_login(user)
            result = self.client.get(reverse("documents"))
            self.assertEqual(result.status_code, 200)
            self.assertEqual(b"RAG_GPU_PROFILE=r9_290" in result.content, admin)

    def test_settings_are_opt_in_and_explicit_admin_settings_win(self):
        cfg = AIConfiguration(
            ollama_chat_extra={"num_gpu": 0, "num_batch": 32}, ollama_embed_extra={"num_thread": 3}
        )
        self.assertEqual(ollama_embedding_options(cfg), {"num_gpu": 12, "num_thread": 3})
        self.assertEqual(ollama_chat_options(cfg)["num_gpu"], 0)
        self.assertEqual(ollama_chat_options(cfg)["num_batch"], 32)
        self.assertEqual(ollama_chat_options(AIConfiguration())["num_gpu"], 12)
        self.assertEqual(ai._ollama_embedding_payload(None, ["text"])["options"]["num_gpu"], 12)
        self.assertEqual(cfg.ollama_embed_extra, {"num_thread": 3})
        before = ai.configuration_signature()
        with patch.dict(os.environ, RAG_OLLAMA_GPU_LAYERS="0"):
            self.assertEqual(ollama_embedding_options(cfg)["num_gpu"], 0)
            self.assertNotEqual(before, ai.configuration_signature())
        for invalid in ("-10", "99999", "abc"):
            with patch.dict(os.environ, RAG_OLLAMA_GPU_LAYERS=invalid):
                self.assertEqual(ollama_embedding_options(cfg)["num_gpu"], 12)
        with patch.dict(os.environ, RAG_GPU_PROFILE=""):
            self.assertNotIn("options", ai._ollama_embedding_payload(None, ["text"]))
            self.assertNotIn("num_gpu", ollama_chat_options(AIConfiguration()))
            self.assertNotEqual(before, ai.configuration_signature())

    @patch("knowledge.ai_providers.requests.post")
    def test_local_embedding_does_not_inherit_chat_settings_with_profile(self, post):
        AIConfiguration.objects.create(
            pk=1, ollama_chat_extra={"num_gpu": 0, "num_thread": 6}, ollama_embed_extra={"num_thread": 2}
        )
        post.return_value = response(embeddings=[[0.1, 0.2]])
        self.assertEqual(ai.embeddings(["Tekst"]), [[0.1, 0.2]])
        self.assertEqual(post.call_args.kwargs["json"]["options"], {"num_gpu": 12, "num_thread": 2})

    @patch("knowledge.ai_providers.requests.post")
    def test_long_input_is_not_silently_truncated_or_mixed_with_neighbors(self, post):
        before, long, after = "krótki", "Przegląd serwera co środę.", "ostatni"
        error = response(413, error="the input length exceeds the context length")
        post.side_effect = [
            error,
            response(embeddings=[[0, 1]]),
            error,
            response(embeddings=[[1, 0], [0, 1]]),
            response(embeddings=[[-1, 0]]),
        ]
        vectors = ai.embeddings([before, long, after])
        self.assertEqual(vectors[0], [0, 1])
        self.assertEqual(vectors[2], [-1, 0])
        self.assertAlmostEqual(vectors[1][0], 2**-0.5)
        self.assertAlmostEqual(vectors[1][1], 2**-0.5)
        batches = [call.kwargs["json"] for call in post.call_args_list]
        self.assertTrue(all(b["truncate"] is False for b in batches))
        self.assertTrue(all("num_batch" not in b["options"] for b in batches))
        self.assertEqual("".join(batches[3]["input"]), long)
        self.assertEqual(len(batches[3]["input"]), 2)

    @patch("knowledge.ai_providers.requests.post")
    def test_split_retries_are_bounded_and_only_for_encoder_length_errors(self, post):
        for status, error, calls in (
            (400, "input length exceeds limit", 5),
            (400, "bad model", 1),
            (503, "busy", 1),
        ):
            post.reset_mock()
            post.return_value = response(status, error=error)
            with self.assertRaises(ai.AIProviderError):
                ai.embeddings(["duży tekst " * 60])
            self.assertEqual(post.call_count, calls)
        with patch.dict(os.environ, RAG_GPU_PROFILE=""):
            post.reset_mock()
            post.side_effect = [response(413), response(embeddings=[[1, 0], [0, 1]])]
            self.assertEqual(len(ai.embeddings(["test tekstu"])), 1)
            self.assertNotIn("options", post.call_args.kwargs["json"])
            self.assertFalse(post.call_args.kwargs["json"]["truncate"])

    @patch("knowledge.ai_providers.requests.post")
    def test_rejects_bad_vectors_after_splitting(self, post):
        for vectors in ([[1, 0], [-1, 0]], [[1, 0], [1]], [[float("inf"), 1], [1, 1]], [[1, 2]]):
            post.side_effect = [response(413), response(embeddings=vectors)]
            with self.assertRaises(ai.AIProviderError):
                ai.embeddings(["zbyt długi tekst"])

    @patch("knowledge.ai_providers.requests.post")
    def test_oom_retries_once_on_cpu_without_altering_prompt_or_options(self, post):
        post.side_effect = [
            response(500, error="VK_ERROR_OUT_OF_DEVICE_MEMORY"),
            response(embeddings=[[1, 2]]),
        ]
        self.assertEqual(ai.embeddings(["fragment"]), [[1, 2]])
        self.assertEqual(post.call_count, 2)
        first, second = post.call_args_list
        self.assertEqual(first.args, (LOCAL + "/api/embed",))
        self.assertEqual(first.args, second.args)
        self.assertFalse(second.kwargs["allow_redirects"])
        original = first.kwargs["json"]
        self.assertEqual(original["options"]["num_gpu"], 12)
        self.assertEqual(
            second.kwargs["json"], {**original, "options": {**original["options"], "num_gpu": 0}}
        )

    @patch("knowledge.ai_providers.requests.post")
    def test_chat_diagnostics_report_effective_cpu_fallback(self, post):
        post.side_effect = [
            response(503, error="Vulkan GPU allocation failed"),
            response(message={"content": "OK"}),
        ]
        diag = ai.test_configuration(test_embeddings=False)["llm_diagnostics"]
        self.assertEqual(diag["model"], "chat:1b")
        self.assertFalse(diag["passed"])
        self.assertEqual(next(p["sent"] for p in diag["parameters"] if p["name"] == "num_gpu"), 0)

    @patch("knowledge.ai_providers.requests.post")
    def test_no_extra_post_on_timeout_redirect_bad_gateway_or_disabled_gpu(self, post):
        for result in (
            response(404),
            response(307),
            response(500, error="server stopped"),
            requests.Timeout(),
        ):
            post.reset_mock()
            post.side_effect = [result]
            with self.assertRaises(ai.AIProviderError):
                ai.answer("q", "test")
            post.assert_called_once()
        for config in ({"RAG_OLLAMA_GPU_LAYERS": "0"}, {"RAG_GPU_PROFILE": ""}):
            post.reset_mock()
            post.side_effect = [response(500, error="VRAM")]
            with patch.dict(os.environ, config), self.assertRaises(ai.AIProviderError):
                ai.answer("q", "test")
            post.assert_called_once()

    @patch("knowledge.ai_providers.requests.post")
    def test_cpu_retry_does_not_follow_redirects_or_loop(self, post):
        for result in (response(307), response(500, error="VRAM")):
            post.reset_mock()
            post.side_effect = [response(500, error="VRAM"), result]
            with self.assertRaises(ai.AIProviderError):
                ai.embeddings(["fragment"])
            self.assertEqual(post.call_count, 2)
            self.assertFalse(post.call_args.kwargs["allow_redirects"])

    @patch("knowledge.local_models.requests.get")
    @patch.object(radeon, "opencl_status", return_value={"active": False, "detail": "CPU"})
    def test_placement_never_assumes_gpu_use_or_exposes_unrelated_models(self, status, get):
        tags = response(models=[{"name": "vectors:latest"}, {"model": "chat:1b"}])
        ps = response(
            models=[
                {"name": "vectors:latest", "size_vram": 0},
                {"model": "chat:1b", "size_vram": 1024**3},
                {"name": "private", "size_vram": 23},
            ]
        )
        get.side_effect = [tags, tags, ps]
        inventory = local_models.model_inventory()
        status.assert_not_called()
        self.assertNotIn("memory", inventory)
        self.assertTrue(inventory["embed"])
        result = local_models.model_inventory(include_compute=True)
        self.assertEqual(result["memory"], {"embed": "CPU · 0 MiB VRAM", "chat": "GPU · 1024 MiB VRAM"})
        self.assertNotIn("private", str(result))
        get.assert_called_with(LOCAL + "/api/ps", timeout=(0.6, 1.5), allow_redirects=False)

    @patch("knowledge.local_models.requests.get")
    def test_memory_unknown_when_unloaded_missing_or_bad_data(self, get):
        get.side_effect = [
            response(models=[]),
            response(models=[{"name": "chat", "size_vram": "oops"}]),
            response(301),
            requests.Timeout(),
        ]
        for expected in [
            "model poza pamięcią",
            "brak danych o pamięci",
            "brak danych o pamięci",
            "brak danych o pamięci",
        ]:
            self.assertEqual(local_models.placements(LOCAL, output="chat")["output"], expected)
        get.reset_mock()
        local_models.placements("http://remote.invalid:11434", output="chat")
        get.assert_not_called()

    @patch("knowledge.management.commands.radeon.radeon.device_names", return_value=[])
    @patch(
        "knowledge.management.commands.radeon.radeon.opencl_status",
        return_value={"active": False, "detail": "CPU"},
    )
    @patch("knowledge.management.commands.radeon.placements", return_value={"current": "GPU · 64 MiB VRAM"})
    @patch("knowledge.management.commands.radeon.model_inventory")
    @patch("knowledge.ai_providers.requests.post")
    def test_probe_uses_only_synthetic_data_and_xchecks_each_model(
        self, post, inventory, placement, status, names
    ):
        inventory.return_value = {
            "connection": True,
            "embed": True,
            "chat": True,
            "embed_name": "vectors",
            "chat_name": "chat:1b",
        }
        post.side_effect = [response(embeddings=[[1, 2]]), response(message={"content": "OK"})]
        out = io.StringIO()
        call_command("radeon", probe=True, stdout=out)
        self.assertEqual(out.getvalue().count("GPU · 64 MiB"), 2)
        self.assertEqual(
            [call.args[0] for call in post.call_args_list], [LOCAL + "/api/embed", LOCAL + "/api/chat"]
        )
        self.assertEqual(placement.call_count, 2)
        self.assertEqual(post.call_args.kwargs["json"]["options"]["num_predict"], 24)
        self.assertEqual(post.call_args.kwargs["json"]["keep_alive"], "30s")

    @patch.object(radeon, "device_names", return_value=[])
    @patch.object(radeon, "opencl_status", return_value={"active": False, "detail": "CPU"})
    @patch("knowledge.local_models.requests.get")
    def test_benchmark_rejects_cpu_fallback_without_querying_ollama(self, get, status, names):
        with self.assertRaisesMessage(CommandError, "aktywnego OpenCL"):
            call_command("radeon", benchmark=True, stdout=io.StringIO())
        get.assert_not_called()

    @patch.object(radeon, "device_names", return_value=[])
    @patch.object(radeon, "opencl_status", return_value={"active": False, "detail": "CPU"})
    @patch("knowledge.management.commands.radeon.model_inventory", side_effect=DatabaseError("PRIVATE"))
    def test_first_run_explains_migration_without_exposing_database_details(self, inventory, status, names):
        with self.assertRaisesMessage(CommandError, "python manage.py migrate") as error:
            call_command("radeon", stdout=io.StringIO())
        self.assertNotIn("PRIVATE", str(error.exception))

    @patch.object(radeon, "_load")
    def test_benchmark_rejects_incorrect_results(self, load):
        engine = Mock()
        engine.score.return_value = [1.0] * 256
        load.return_value = radeon._Runtime(engine)
        with self.assertRaises(ArithmeticError):
            radeon.benchmark(ranking.cosine)

    @patch("knowledge.management.commands.radeon.shutil.which", return_value="/usr/bin/ollama")
    @patch(
        "knowledge.management.commands.radeon.socket.create_connection", side_effect=ConnectionRefusedError
    )
    @patch("knowledge.management.commands.radeon.subprocess.run")
    def test_serve_stays_local_with_restricted_memory_and_no_django_secrets(self, run, connection, binary):
        with patch.dict(
            os.environ, DJANGO_SECRET_KEY="secret", POSTGRES_PASSWORD="secret", OLLAMA_HOST="0.0.0.0"
        ):
            call_command("radeon", serve=True, device=1, stdout=io.StringIO())
        self.assertEqual(run.call_args.args[0], ["/usr/bin/ollama", "serve"])
        env = run.call_args.kwargs["env"]
        self.assertEqual(env["OLLAMA_HOST"], "127.0.0.1:11434")
        for key in (
            "OLLAMA_NO_CLOUD",
            "OLLAMA_VULKAN",
            "OLLAMA_MAX_LOADED_MODELS",
            "OLLAMA_NUM_PARALLEL",
            "GGML_VK_VISIBLE_DEVICES",
        ):
            self.assertEqual(env[key], "1")
        self.assertNotIn("DJANGO_SECRET_KEY", env)
        self.assertNotIn("POSTGRES_PASSWORD", env)

    @patch("knowledge.management.commands.radeon.shutil.which", return_value="/usr/bin/ollama")
    @patch("knowledge.management.commands.radeon.socket.create_connection")
    @patch("knowledge.management.commands.radeon.subprocess.run")
    def test_never_replaces_running_server_or_accepts_invalid_device(self, run, connect, binary):
        for opts in ({"serve": True}, {"device": 1}, {"serve": True, "device": -1}):
            with self.assertRaises(CommandError):
                call_command("radeon", **opts, stdout=io.StringIO())
        run.assert_not_called()
