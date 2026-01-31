from flask import Flask, request, redirect
from pyngrok import ngrok
from google_auth_oauthlib.flow import Flow
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from google.cloud import firestore
import json

app = Flask(__name__)
db = firestore.Client(project="timekeeperbot-481121")

SCOPES = [
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/tasks",
    "https://www.googleapis.com/auth/documents"
]

# =================== LOGIN ===================
@app.route("/login/<int:chat_id>")
def login(chat_id):
    flow = Flow.from_client_secrets_file(
        "credentials.json",
        scopes=SCOPES,
        redirect_uri=f"{PUBLIC_URL}/oauth2callback"
    )
    auth_url, state = flow.authorization_url(
        access_type="offline",
        include_granted_scopes="true",
        prompt="consent"
    )

    db.collection("users").document(str(chat_id)).set(
        {"oauth_state": state},
        merge=True
    )

    return redirect(auth_url)

# =================== CALLBACK ===================
@app.route("/oauth2callback")
def oauth2callback():
    state = request.args.get("state")
    code = request.args.get("code")
    users = db.collection("users").where("oauth_state", "==", state).stream()
    user_doc = next(users, None)
    if not user_doc:
        return "❌ Пользователь не найден"

    chat_id = int(user_doc.id)

    flow = Flow.from_client_secrets_file(
        "credentials.json",
        scopes=SCOPES,
        redirect_uri=f"{PUBLIC_URL}/oauth2callback",
        state=state
    )
    flow.fetch_token(code=code)
    creds = flow.credentials
    db.collection("users").document(str(chat_id)).set(
        {"google_tokens": json.loads(creds.to_json())},
        merge=True
    )

    return f"✅ Авторизация успешна! Можно вернуться в Telegram и продолжить работу с ботом."

# =================== RUN SERVER ===================
if __name__ == "__main__":
    PUBLIC_URL = ngrok.connect(5000, bind_tls=True).public_url
    print(f"🌐 Публичный URL: {PUBLIC_URL}")
    app.run(port=5000)
