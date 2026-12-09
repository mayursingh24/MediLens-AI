import os

os.environ.setdefault("MEDILENS_NO_EAGER_APP", "1")
from app import create_app

app = create_app()

if __name__ == "__main__":
    port = int(os.getenv("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
