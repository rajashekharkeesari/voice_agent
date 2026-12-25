from fastapi import FastAPI,WebSocket,WebSocketDisconnect
from backend.pipecat import bot

app = FastAPI()

@app.websocket("/voice")
async def voice_websocket(websocket: WebSocket):

    await websocket.accept()

    print("Voice connection established")

    try:
        while True:
            audio_chunk = await websocket.receive_bytes()
            result = await bot(audio_chunk)
            websocket.send_bytes(result)      
    except WebSocketDisconnect:
        print("Voice connection disconnected")
