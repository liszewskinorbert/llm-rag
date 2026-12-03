"""Szyfrowanie kluczy API kluczem poza bazą SQLite.
Na Windows plik klucza znajduje się w %LOCALAPPDATA%/DjangoRAG; ogranicz ACL.
Backup musi obejmować oba elementy: bazę i plik klucza.
"""
import os
from pathlib import Path
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings


def key_path():
    folder = Path(os.environ.get('LOCALAPPDATA') or Path.home() / '.local' / 'share') / 'DjangoRAG'
    return Path(getattr(settings, 'AI_SECRET_KEY_FILE', folder / 'credential.key'))


def _fernet(create=False):
    path = key_path()
    if not path.exists():
        if not create:
            raise RuntimeError('Brak lokalnego klucza szyfrującego. Przywróć go z kopii bezpieczeństwa.')
        path.parent.mkdir(parents=True, exist_ok=True)
        # Tryb 600 na POSIX; na Windows ogranicz uprawnienia katalogu przez ACL użytkownika.
        try:
            with path.open('xb') as f:
                f.write(Fernet.generate_key())
            os.chmod(path, 0o600)
        except FileExistsError:
            pass
    return Fernet(path.read_bytes().strip())


def encrypt_secret(value):
    return _fernet(create=True).encrypt(value.encode('utf-8')).decode('ascii')


def decrypt_secret(value):
    if not value:
        return ''
    try:
        return _fernet(create=False).decrypt(value.encode('ascii')).decode('utf-8')
    except InvalidToken as exc:
        raise RuntimeError('Nie można odszyfrować klucza API; sprawdź plik klucza szyfrującego.') from exc
