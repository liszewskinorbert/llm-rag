"""Optional on-device OCR of PDF pages with no text layer."""

import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from django.conf import settings

from .tabular import ImportProblem

MAX_OCR_PAGES = 10


def read_scan(path, page):
    render = shutil.which("pdftoppm")
    tesseract = shutil.which("tesseract")
    if not render or not tesseract:
        raise ImportProblem("Do OCR potrzebne są Poppler (pdftoppm) i Tesseract z językiem polskim.")
    try:
        with TemporaryDirectory() as tmp:
            base = Path(tmp) / "page"
            subprocess.run(
                [
                    render,
                    "-f",
                    str(page),
                    "-l",
                    str(page),
                    "-singlefile",
                    "-scale-to",
                    "2400",
                    "-gray",
                    str(Path(path).resolve()),
                    str(base),
                ],
                cwd=tmp,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=15,
                check=True,
            )
            result = subprocess.run(
                [tesseract, str(base.with_suffix(".pgm")), "stdout", "-l", settings.RAG_OCR_LANG],
                cwd=tmp,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=25,
                check=True,
            )
            return result.stdout.decode("utf-8")
    except subprocess.TimeoutExpired:
        raise ImportProblem(f"OCR strony {page} trwa zbyt długo. Podziel PDF na mniejsze pliki.") from None
    except (OSError, UnicodeError, subprocess.CalledProcessError):
        raise ImportProblem(
            f"Nie udało się odczytać strony {page}. Sprawdź Poppler i języki Tesseract."
        ) from None
