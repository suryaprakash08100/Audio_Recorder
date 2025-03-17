from fastapi import FastAPI, Query, File, UploadFile, HTTPException
from fastapi.responses import JSONResponse
import os
import io
import uuid
import magic
import google.generativeai as genai
from pydub import AudioSegment
from datetime import datetime, timedelta
from pymongo import MongoClient
from dotenv import load_dotenv
import re
import subprocess
import json

# Load environment variables
load_dotenv()

# Initialize FastAPI app
app = FastAPI()

# Configure MongoDB
MONGO_URI = os.getenv("MONGODB_URI")
client = MongoClient(MONGO_URI)
db = client["audio_trans"]
transcription_collection = db["transcriptions"]

# Configure Google Gemini API
GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY")
if not GOOGLE_API_KEY:
    raise ValueError("GOOGLE_API_KEY not set. Please set it in the .env file.")

genai.configure(api_key=GOOGLE_API_KEY)
model = genai.GenerativeModel("gemini-2.0-flash")

# Silence detection settings
SILENCE_THRESHOLD = -35  # dB
MIN_SILENCE_DURATION = 50  # seconds

# Directory for storing uploaded audio files
UPLOAD_DIR = "uploads"
os.makedirs(UPLOAD_DIR, exist_ok=True)

def extract_transcription_and_categories(response_text):
    """Extract transcription and categories from JSON-embedded text."""
    try:
        # Clean up and parse the transcription and categories
        cleaned_text = response_text.strip()
        
        # Assuming the response text from Gemini is already formatted correctly
        parsed_json = json.loads(cleaned_text)  # Parse the cleaned text

        transcription = parsed_json.get("transcription", "").strip()
        categories = parsed_json.get("categories", [])
        
        # Clean categories to avoid unexpected words
        cleaned_categories = [
            {
                "topic": category.get("topic", "").strip(),
                "sentiment": category.get("sentiment", "").strip(),
                "tag": category.get("tag", "").strip()
            }
            for category in categories
        ]

        return transcription, cleaned_categories
    except json.JSONDecodeError:
        return response_text.strip(), []


def get_audio_duration(file_path):
    """Returns the duration of the audio file in seconds."""
    audio = AudioSegment.from_file(file_path)
    return len(audio) / 1000  # Convert milliseconds to seconds


def detect_audio_and_silence_ffmpeg(file_path):
    """Detects audio and silence segments using FFmpeg."""
    cmd = [
        "ffmpeg", "-i", file_path, "-af", "silencedetect=noise=-35dB:d=50", "-f", "null", "-"
    ]
    
    process = subprocess.run(cmd, stderr=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    output = process.stderr

    silence_blocks = []
    audio_blocks = []

    silence_start = None
    total_duration = get_audio_duration(file_path)

    for line in output.split("\n"):
        if "silence_start" in line:
            silence_start = float(line.split("silence_start: ")[1].strip())

        if "silence_end" in line and silence_start is not None:
            silence_end = float(line.split("silence_end: ")[1].split(" |")[0].strip())
            silence_duration = silence_end - silence_start
            if silence_duration >= MIN_SILENCE_DURATION:
                silence_blocks.append((silence_start, silence_end))
            silence_start = None

    # Generate audio segments (inverse of silence)
    last_end = 0.0
    for start, end in silence_blocks:
        if last_end < start:
            audio_blocks.append((last_end, start))
        last_end = end

    if last_end < total_duration:
        audio_blocks.append((last_end, total_duration))

    return audio_blocks, silence_blocks

def get_gemini_prompt():
    return """Analyze the provided audio transcript and extract relevant information. For each segment of the transcript, identify the speaker and return the transcribed text. Then, categorize the transcribed content based on the following predefined categories, using the provided structure:
1.*Topic: The main category of the conversation. This will now be the **subtopic* in the original structure. The topic could be something like "Bathroom" or "Fuel Pump."
2. *Sentiment: Based on the transcription, classify the sentiment as **positive, **negative, or **neutral*.
3. *Tag*: A short description of what was said in that segment. For example, "Dirty bathroom" or "Out of order."

You need to identify the *Topic* (this was originally "subtopic"), which represents the area of discussion. For example:
- If the transcription is about "bathroom," it should be categorized under "Bathroom."
- If it’s about "fuel pumps," it should go under "Fuel Pump."

Predefined Categories:

* *Customer Experience*:
    * Bathroom
    * Fuel Pump
* *Car Wash*:
    * Vacuum
    * Air Machine
* *Cashier Engagement*:
    * Greeting
    * Friendly
    * Knowledgeable
    * Helpful
* *Marketing & Promotion*:
    * (No predefined subcategories)

---

### Example Output:
The output should be formatted as follows for each transcription segment:
- *transcription*: The text of the transcription (e.g., "Speaker1: The bathroom was dirty.")
- *categories*: An array of objects, each containing:
    * *topic*: The main category (e.g., "Bathroom").
    * *sentiment*: The sentiment of the transcription (either "positive", "negative", or "neutral").
    * *tag*: A brief description of the transcribed segment (e.g., "Dirty bathroom").

Here’s the expected structure for the response:

{
  "transcription": "Speaker1: The bathroom was dirty.",
  "categories": [
    {
      "topic": "Bathroom",
      "sentiment": "negative",
      "tag": "Dirty bathroom"
    }
  ]
}

### Important Notes:
- Make sure the sentiment is based on the overall tone of the transcription segment. For example, phrases like "could be better" would imply a negative sentiment, while "good experience" would be positive.
- If no specific sentiment or category applies, return an empty array for *categories*.
"""

@app.post("/upload/")
async def process_audio(file: UploadFile = File(...), store_id: str = None):
    try:
        contents = await file.read()
        mime_type = magic.from_buffer(contents, mime=True)
        if not mime_type.startswith("audio/"):
            raise HTTPException(status_code=400, detail="Invalid file type. Please upload an audio file.")

        if store_id is None:
            store_id = str(uuid.uuid4())

        file_extension = file.filename.split(".")[-1]
        file_name = datetime.now().strftime("%Y-%m-%d_%H-%M-%S") + f".{file_extension}"
        file_path = os.path.join(UPLOAD_DIR, file_name)
        with open(file_path, "wb") as f:
            f.write(contents)

        total_duration = get_audio_duration(file_path)
        audio_blocks, silence_blocks = detect_audio_and_silence_ffmpeg(file_path)
        transcription_list = []
        one_to_many_speakers = set()
        empty_block = len(silence_blocks) > 0
        recording_start_time = datetime.utcnow()
        gemini_prompt = get_gemini_prompt()
        
        for start, end in audio_blocks:
            audio_segment = AudioSegment.from_file(file_path)
            start_ms, end_ms = int(start * 1000), int(end * 1000)
            segment = audio_segment[start_ms:end_ms]

            segment_bytes = io.BytesIO()
            segment.export(segment_bytes, format="wav")
            segment_bytes.seek(0)

            response = model.generate_content([gemini_prompt, {"mime_type": "audio/wav", "data": segment_bytes.getvalue()}], stream=False)
            response.resolve()
            transcription_text = response.text.strip()
             # Parse the JSON response
            try:
                cleaned_text = transcription_text.strip().strip("json").strip("")
                parsed_json = json.loads(cleaned_text)
                
                transcription_data = parsed_json.get("transcription", [])

                for segment_data in transcription_data:
                     speakers = re.findall(r"(Speaker\d+):", segment_data.get("transcription",""))
                     one_to_many_speakers.update(speakers)
                     transcription_list.append({
                        "start": (recording_start_time + timedelta(seconds=start)).isoformat() + "Z",
                        "end": (recording_start_time + timedelta(seconds=end)).isoformat() + "Z",
                         "transcription": segment_data.get("transcription",""),
                        "categories": segment_data.get("categories",[])
                    })
            except json.JSONDecodeError:
                speakers = re.findall(r"(Speaker\d+):", transcription_text)
                one_to_many_speakers.update(speakers)
                transcription_list.append({
                    "start": (recording_start_time + timedelta(seconds=start)).isoformat() + "Z",
                    "end": (recording_start_time + timedelta(seconds=end)).isoformat() + "Z",
                     "transcription": transcription_text,
                })
        
        transcription_collection.insert_one({
            "store_id": store_id,
            "file_name": file_name,
            "start": recording_start_time.isoformat() + "Z",
            "end": (recording_start_time + timedelta(seconds=total_duration)).isoformat() + "Z",
            "transcription": transcription_list,  # Store categories separately
            "empty": empty_block,
            "one_to_many": list(one_to_many_speakers),
            "silence_blocks": [
                {"start": (recording_start_time + timedelta(seconds=start)).isoformat() + "Z",
                 "end": (recording_start_time + timedelta(seconds=end)).isoformat() + "Z"}
                for start, end in silence_blocks
            ]
        })

        return JSONResponse(content={
            "message": "File processed successfully",
            "store_id": store_id,
            "file_name": file_name,
            "transcription": transcription_list, # Separate categories field in response
            "empty": empty_block,
            "one_to_many": list(one_to_many_speakers),
             "silence_blocks": [
                {"start": (recording_start_time + timedelta(seconds=start)).isoformat() + "Z",
                 "end": (recording_start_time + timedelta(seconds=end)).isoformat() + "Z"}
                for start, end in silence_blocks
            ]
        })
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

