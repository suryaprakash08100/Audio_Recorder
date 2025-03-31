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
from typing import Optional
import logging
from dateutil.parser import parse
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
    """Extract transcription and categories from JSON-embedded text, handling both single objects and lists."""
    try:
        # Remove Markdown code blocks (```json and ```)
        cleaned_text = response_text.replace("```json", "").replace("```", "").strip()
        
        # Parse the cleaned text as JSON
        parsed_json = json.loads(cleaned_text)

        # If parsed_json is a list, process each item; if it's a dict, treat it as a single item
        if isinstance(parsed_json, list):
            transcriptions = []
            for item in parsed_json:
                transcription = item.get("transcription", "").strip()
                categories = item.get("categories", [])
                cleaned_categories = [
                    {
                        "topic": category.get("topic", "").strip(),
                        "sentiment": category.get("sentiment", "").strip(),
                        "tag": category.get("tag", "").strip()
                    }
                    for category in categories
                ]
                transcriptions.append({"text": transcription, "categories": cleaned_categories})
            return transcriptions
        else:
            # Handle single object case
            transcription = parsed_json.get("transcription", "").strip()
            categories = parsed_json.get("categories", [])
            cleaned_categories = [
                {
                    "topic": category.get("topic", "").strip(),
                    "sentiment": category.get("sentiment", "").strip(),
                    "tag": category.get("tag", "").strip()
                }
                for category in categories
            ]
            return [{"text": transcription, "categories": cleaned_categories}]
    except json.JSONDecodeError:
        # If parsing fails, return a single entry with raw text and empty categories
        return [{"text": response_text.strip(), "categories": []}]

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
1.**Topic**: The main category of the conversation (e.g., "Bathroom" or "Fuel Pump").
2. **Sentiment**: Based on the transcription, classify the sentiment as **positive**, **negative**, or **neutral**.
3. **Tag**: A short description of what was said in that segment (e.g., "Dirty bathroom" or "Out of order").

*Predefined Categories:*
* **Customer Experience**: Bathroom, Fuel Pump
* **Car Wash**: Vacuum, Air Machine
* **Cashier Engagement**: Greeting, Friendly, Knowledgeable, Helpful
* **Marketing & Promotion**: (No predefined subcategories)

---

### Expected Output:
Return a JSON object for each segment:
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

### Notes:
- Sentiment should reflect the tone (e.g., "could be better" is negative, "good experience" is positive).
- If no category applies, return an empty array for **categories**.
"""
@app.post("/upload")  # No trailing slash to match Go code exactly
async def upload_audio(file: UploadFile = File(...)):
    try:
        # Read file contents
        contents = await file.read()
        
        # Basic validation (ensure it’s audio)
        mime_type = magic.from_buffer(contents, mime=True)
        if not mime_type.startswith("audio/"):
            raise HTTPException(status_code=400, detail="Invalid file type. Please upload an audio file.")

        # Optional: Save file (remove if you don’t need local storage)
        file_path = os.path.join(UPLOAD_DIR, file.filename)
        with open(file_path, "wb") as f:
            f.write(contents)

        # Return success response
        return JSONResponse(content={"message": "File uploaded successfully", "filename": file.filename}, status_code=200)

    except Exception as e:
        # Log error and return failure (Go will retry)
        raise HTTPException(status_code=500, detail=f"Upload failed: {str(e)}")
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

            # Extract transcription and categories as a list of objects
            transcription_entries = extract_transcription_and_categories(transcription_text)

            # Process each entry
            for entry in transcription_entries:
                transcription = entry["text"]
                categories = entry["categories"]

                # Extract speakers
                speakers = re.findall(r"(Speaker\d+):", transcription)
                one_to_many_speakers.update(speakers)

                # Append to transcription list with timestamps
                transcription_list.append({
                    "start": (recording_start_time + timedelta(seconds=start)).isoformat() + "Z",
                    "end": (recording_start_time + timedelta(seconds=end)).isoformat() + "Z",
                    "transcription": transcription,
                    "categories": categories
                })

        # Insert into MongoDB
        transcription_collection.insert_one({
            "store_id": store_id,
            "file_name": file_name,
            "start": recording_start_time.isoformat() + "Z",
            "end": (recording_start_time + timedelta(seconds=total_duration)).isoformat() + "Z",
            "transcriptions": transcription_list,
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
            "transcriptions": transcription_list,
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

@app.get("/get-transcriptions")
async def get_transcriptions(
    store_id: str,
    file_name: str,
    start: str,
    end: str,
    topic: Optional[str] = None
):
    logging.info(f"Received request with store_id: {store_id}, file_name: {file_name}, start: {start}, end: {end}, topic: {topic}")

    pipeline = [
        {
            "$match": {
                "store_id": store_id,
                "file_name": file_name
            }
        },
        {
            "$unwind": "$transcriptions"
        },
        {
            "$match": {
                "transcriptions.start": start,
                "transcriptions.end": end
            }
        }
    ]

    # Apply topic filter if provided
    if topic:
        pipeline.append({
            "$match": {
                "transcriptions.categories.topic": topic
            }
        })

    # Project the required fields
    pipeline.append({
        "$project": {
            "_id": 0,
            "start": "$transcriptions.start",
            "end": "$transcriptions.end",
            "transcription": "$transcriptions.transcription",
            "categories": "$transcriptions.categories"
        }
    })

    # Run the aggregation pipeline
    result = list(transcription_collection.aggregate(pipeline))

    # Add metadata
    response = {
        "count": len(result),
        "transcriptions": result
    }

    return response
@app.get("/search")
async def search_sentiment(
    start: str = Query(..., description="Start timestamp in ISO format"),
    end: str = Query(..., description="End timestamp in ISO format"),
    store_id: Optional[str] = None,
    category: Optional[str] = None
):
    logging.info(f"Received search request: start={start}, end={end}, store_id={store_id}, category={category}")
    try:
        start_dt = parse(start)
        end_dt = parse(end)
        time_diff = (end_dt - start_dt).days
        logging.info(f"Time difference: {time_diff} days")

        if time_diff > 15:
            date_format = {"$dateToString": {"format": "%Y-%m-%dT00:00:00Z", "date": {"$dateFromString": {"dateString": "$transcriptions.start"}}}}
        else:
            date_format = {"$dateToString": {"format": "%Y-%m-%dT%H:00:00Z", "date": {"$dateFromString": {"dateString": "$transcriptions.start"}}}}

        pipeline = [
            {
                "$match": {
                    "transcriptions": {
                        "$elemMatch": {
                            "start": {"$gte": start, "$lte": end}
                        }
                    }
                }
            },
            *([{"$match": {"store_id": store_id}}] if store_id else []),
            {"$unwind": "$transcriptions"},
            {
                "$match": {
                    "transcriptions.start": {"$gte": start, "$lte": end}
                }
            },
            {"$unwind": "$transcriptions.categories"},
            *([{"$match": {"transcriptions.categories.topic": category}}] if category else []),
            {
                "$group": {
                    "_id": {
                        "date": date_format,
                        "sentiment": "$transcriptions.categories.sentiment"
                    },
                    "count": {"$sum": 1}
                }
            },
            {
                "$group": {
                    "_id": "$_id.date",
                    "sentiments": {
                        "$push": {
                            "sentiment": "$_id.sentiment",
                            "count": "$count"
                        }
                    }
                }
            },
            {"$sort": {"_id": 1}},
            {
                "$project": {
                    "_id": 0,
                    "date": "$_id",
                    "positive": {
                        "$sum": {
                            "$map": {
                                "input": "$sentiments",
                                "as": "s",
                                "in": {
                                    "$cond": [
                                        {"$eq": ["$$s.sentiment", "positive"]},
                                        "$$s.count",
                                        0
                                    ]
                                }
                            }
                        }
                    },
                    "negative": {
                        "$sum": {
                            "$map": {
                                "input": "$sentiments",
                                "as": "s",
                                "in": {
                                    "$cond": [
                                        {"$eq": ["$$s.sentiment", "negative"]},
                                        "$$s.count",
                                        0
                                    ]
                                }
                            }
                        }
                    },
                    "neutral": {
                        "$sum": {
                            "$map": {
                                "input": "$sentiments",
                                "as": "s",
                                "in": {
                                    "$cond": [
                                        {"$eq": ["$$s.sentiment", "neutral"]},
                                        "$$s.count",
                                        0
                                    ]
                                }
                            }
                        }
                    }
                }
            }
        ]

        result = list(transcription_collection.aggregate(pipeline))
        logging.info(f"Pipeline result: {result}")
        return result

    except Exception as e:
        logging.error(f"Error in search_sentiment: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))
