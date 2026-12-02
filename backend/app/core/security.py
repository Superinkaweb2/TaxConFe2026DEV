import bcrypt

PASSWORD_MIN_LENGTH = 8


def hash_password(password: str) -> str:
    """Hashea una contraseña con bcrypt; nunca se guarda texto plano."""
    return bcrypt.hashpw(
        password.encode("utf-8"), bcrypt.gensalt()
    ).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    """Verifica una contraseña contra el hash bcrypt almacenado."""
    try:
        return bcrypt.checkpw(
            password.encode("utf-8"), password_hash.encode("utf-8")
        )
    except ValueError:
        return False
