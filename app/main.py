from fastapi import FastAPI

app = FastAPI(title="Lumina")

@app.get("/")
def health():
    return {"status": "Lumina core online"}
