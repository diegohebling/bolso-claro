"""Login com Google (Gmail) via Google Identity Services.

O frontend recebe um ID token (JWT) do Google e manda para
POST /auth/google. Aqui o token e verificado de verdade: assinatura,
emissor, audiencia (GOOGLE_CLIENT_ID) e expiracao, usando a biblioteca
oficial google-auth. Sem GOOGLE_CLIENT_ID configurado, o login com
Google fica desligado e o email/senha continua funcionando.
"""
import os


def google_client_id() -> str:
    return os.environ.get("GOOGLE_CLIENT_ID", "").strip()


def verify_google_id_token(credential: str) -> dict:
    """Valida o ID token e devolve as claims. Levanta ValueError se invalido."""
    client_id = google_client_id()
    if not client_id:
        raise ValueError("google_nao_configurado")
    # Import tardio: so carrega quando o login com Google e usado.
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token

    # clock_skew: tolera ate 60s de diferenca de relogio do servidor.
    claims = id_token.verify_oauth2_token(
        credential, google_requests.Request(), client_id,
        clock_skew_in_seconds=60)
    if claims.get("iss") not in ("accounts.google.com",
                                  "https://accounts.google.com"):
        raise ValueError("emissor_invalido")
    return claims
