from fastapi import FastAPI

app = FastAPI(title="Groww Support and Feedback Loop")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
