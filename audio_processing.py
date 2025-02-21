from fastapi import FastAPI, File, UploadFile, HTTPException
from fastapi.responses import JSONResponse
import os
import io
import json
import magic
import google.generativeai as genai
from pydub import AudioSegment
import subprocess
from dotenv import load_dotenv
import re
from datetime import datetime, timedelta

load_dotenv()

app = FastAPI()

GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY")
if not GOOGLE_API_KEY:
    raise ValueError("GOOGLE_API_KEY not set. Please set it in the .env file.")

genai.configure(api_key=GOOGLE_API_KEY)
model = genai.GenerativeModel("gemini-2.0-flash-lite-preview-02-05")

SILENCE_THRESHOLD = -35
MIN_SILENCE_DURATION = 30

@app.post("/upload/")
async def process_audio(file: UploadFile = File(...), start_time: str = "00:00:00"):
    try:
        contents = await file.read()
        mime_type = magic.from_buffer(contents, mime=True)
        
        if not mime_type.startswith("audio/"):
            raise HTTPException(status_code=400, detail="Invalid file type. Please upload an audio file.")
        
        file_path = f"temp_{file.filename}"
        with open(file_path, "wb") as f:
            f.write(contents)
        
        # Detect silence and audio blocks using FFmpeg
        audio_blocks, silence_blocks = detect_audio_and_silence_ffmpeg(file_path)

        # Create metadata
        audio_metadata = []
        total_duration = get_audio_duration(file_path)
        audio_metadata.append({"type": "audio", "start": start_time, "end": calculate_end_time(start_time, total_duration), "duration": round(total_duration, 2)})

        # Prepare audio data and empty blocks for final transcription list
        transcription_list = []

        # Process audio blocks
        for start, end in audio_blocks:
            audio_segment = AudioSegment.from_file(file_path)
            start_ms = int(start * 1000)
            end_ms = int(end * 1000)
            segment = audio_segment[start_ms:end_ms]

            segment_bytes = io.BytesIO()
            segment.export(segment_bytes, format="wav")
            segment_bytes.seek(0)

            prompt = f"""
                Transcribe the audio clip segment.  Return the transcription, and identification like speaker1,speaker2..etc. Do not include any JSON formatting.
            """
            response = model.generate_content([prompt, {"mime_type": "audio/wav", "data": segment_bytes.getvalue()}], stream=False)
            response.resolve()

            try:
                transcription_text = response.text.strip()  # Get the raw text

                # Calculate real-time start and end times
                real_start = calculate_real_time(start_time, start)
                real_end = calculate_real_time(start_time, end)

                # Create a dictionary for the transcription
                transcription_entry = {
                    "transcription": transcription_text,
                    "start": real_start,
                    "end": real_end,
                    "duration": round(end - start, 2)
                }

                # Try to extract speaker information (if Gemini provides it)
                speaker_match = re.search(r"(Speaker\d+):", transcription_text)
                if speaker_match:
                    transcription_entry["Speaker"] = speaker_match.group(1)
                    transcription_entry["transcription"] = transcription_text.replace(speaker_match.group(0), "").strip()  # Remove speaker label from transcription

                transcription_list.append(transcription_entry)

            except Exception as e:
                print(f"Error processing transcription: {str(e)}, Raw Gemini Response: {response.text}")
                real_start = calculate_real_time(start_time, start)
                real_end = calculate_real_time(start_time, end)
                transcription_list.append({"error": str(e), "start": real_start, "end": real_end, "duration": round(end - start, 2)})

        # Process silence blocks
        for start, end in silence_blocks:
            real_start = calculate_real_time(start_time, start)
            real_end = calculate_real_time(start_time, end)
            transcription_list.append({
                "type": "empty_block",
                "start": real_start,
                "end": real_end,
                "duration": round(end - start, 2)
            })

        os.remove(file_path)

        return JSONResponse(content={
            "filename": file.filename,
            "metadata": audio_metadata,
            "transcription": transcription_list
        })

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

def detect_audio_and_silence_ffmpeg(file_path):
    cmd = [
        "ffmpeg", "-i", file_path, "-af", "silencedetect=noise=-35dB:d=30", "-f", "null", "-"
    ]
    process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    _, err = process.communicate()

    log_output = err.decode()

    silences = []
    start_silence = None
    audio_blocks = []
    last_audio_end = 0  # Keep track of last audio end timestamp

    for line in log_output.split("\n"):
        if "silence_start" in line:
            start_silence = float(line.split("silence_start: ")[1])
            if start_silence > last_audio_end and start_silence > 0.1:
                audio_blocks.append((last_audio_end, start_silence))  # Accumulate audio blocks

        elif "silence_end" in line and start_silence is not None:
            end_silence = float(line.split("silence_end: ")[1].split(" |")[0])
            silence_duration = end_silence - start_silence
            if silence_duration >= MIN_SILENCE_DURATION:  # Only count silences > 30 secs
                silences.append((start_silence, end_silence))
                last_audio_end = end_silence  # Update last audio end timestamp
            start_silence = None

    # Append final audio block if not followed by silence
    if last_audio_end < get_audio_duration(file_path):
        audio_blocks.append((last_audio_end, get_audio_duration(file_path)))

    return audio_blocks, silences

def get_audio_duration(file_path):
    cmd = ["ffprobe", "-i", file_path, "-show_entries", "format=duration", "-v", "quiet", "-of", "csv=p=0"]
    result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    return float(result.stdout.strip())

def format_time(seconds):
    return "{:02}:{:02}:{:02}".format(int(seconds) // 3600, (int(seconds) % 3600) // 60, int(seconds) % 60)

def calculate_real_time(start_time, offset_seconds):
    """Calculates the real-world time by adding the offset to the start time."""
    start_datetime = datetime.strptime(start_time, "%H:%M:%S")
    offset = timedelta(seconds=offset_seconds)
    real_datetime = start_datetime + offset
    return real_datetime.strftime("%H:%M:%S")

def calculate_end_time(start_time, duration_seconds):
    """Calculates the end time by adding the duration to the start time."""
    start_datetime = datetime.strptime(start_time, "%H:%M:%S")
    duration = timedelta(seconds=duration_seconds)
    end_datetime = start_datetime + duration
    return end_datetime.strftime("%H:%M:%S")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)