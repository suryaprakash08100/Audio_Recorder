# Audio Recorder

Audio Recorder is a Go application that captures microphone input with PortAudio, writes recordings as WAV files, converts them to MP3 with FFmpeg, and uploads recorded files on a timer.

## Features

- Captures live microphone audio
- Writes temporary WAV files and final MP3 recordings
- Uploads MP3 files from the `recordings/` folder
- Creates missing output folders automatically

## Requirements

- Go 1.23+
- FFmpeg installed and available on `PATH`
- PortAudio installed on the system

## Setup

1. Install Go dependencies:

```bash
go mod download
```

2. Make sure FFmpeg and PortAudio are installed on your machine.

3. Run the application:

```bash
go run main.go
```

## Output Folders

- `recordings/`: final MP3 recordings and temporary WAV files
- `logs/`: application logs

## Notes

- The app converts audio to MP3 after recording.
- Files in `recordings/` are uploaded and removed after a successful upload.
- If you change the upload destination or timing, update the README to match the code.
