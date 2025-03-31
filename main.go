// package main

// import (
// 	"bytes"
// 	"encoding/binary"
// 	"fmt"
// 	"log"
// 	"net/http"
// 	"os"
// 	"path/filepath"
// 	"time"

// 	"github.com/gordonklaus/portaudio"
// )

// const (
// 	sampleRate      = 44100           // CD quality audio
// 	channels        = 2               // Stereo
// 	secondsPerClip  = 5 * 60          // 5 minutes
// 	framesPerBuffer = 1024
// 	endpointURL     = "http://localhost:8000/upload" // Matches your FastAPI server
// )

// type AudioRecorder struct {
// 	stream *portaudio.Stream
// 	buffer []int16
// }

// func NewAudioRecorder() (*AudioRecorder, error) {
// 	err := portaudio.Initialize()
// 	if err != nil {
// 		return nil, fmt.Errorf("failed to initialize portaudio: %v", err)
// 	}

// 	buffer := make([]int16, framesPerBuffer*channels)
// 	stream, err := portaudio.OpenDefaultStream(
// 		0,              // input channels
// 		channels,       // output channels
// 		sampleRate,     // sample rate
// 		framesPerBuffer,
// 		&buffer,
// 	)
// 	if err != nil {
// 		portaudio.Terminate()
// 		return nil, fmt.Errorf("failed to open audio stream: %v", err)
// 	}

// 	return &AudioRecorder{
// 		stream: stream,
// 		buffer: buffer,
// 	}, nil
// }

// func (ar *AudioRecorder) Close() {
// 	if ar.stream != nil {
// 		ar.stream.Close()
// 	}
// 	portaudio.Terminate()
// }

// func (ar *AudioRecorder) RecordClip() ([]byte, error) {
// 	err := ar.stream.Start()
// 	if err != nil {
// 		return nil, fmt.Errorf("failed to start stream: %v", err)
// 	}
// 	defer ar.stream.Stop()

// 	totalSamples := sampleRate * secondsPerClip * channels
// 	audioData := make([]int16, 0, totalSamples)

// 	for len(audioData) < totalSamples {
// 		err = ar.stream.Read()
// 		if err != nil {
// 			return nil, fmt.Errorf("failed to read audio: %v", err)
// 		}
// 		audioData = append(audioData, ar.buffer...)
// 	}

// 	return ar.toWAV(audioData), nil
// }

// func (ar *AudioRecorder) toWAV(data []int16) []byte {
//     buf := new(bytes.Buffer)

//     sampleRate32 := int32(sampleRate)
//     channels16 := int16(channels)
//     bitsPerSample := int16(16)

//     buf.WriteString("RIFF")
//     binary.Write(buf, binary.LittleEndian, int32(36+len(data)*2))
//     buf.WriteString("WAVE")
//     buf.WriteString("fmt ")
//     binary.Write(buf, binary.LittleEndian, int32(16))
//     binary.Write(buf, binary.LittleEndian, int16(1))
//     binary.Write(buf, binary.LittleEndian, channels16)
//     binary.Write(buf, binary.LittleEndian, sampleRate32)
// 	binary.Write(buf, binary.LittleEndian, sampleRate32*int32(channels16)*int32(bitsPerSample)/8) // Fixed line
//     binary.Write(buf, binary.LittleEndian, int16(channels16*bitsPerSample/8))
//     binary.Write(buf, binary.LittleEndian, bitsPerSample)
//     buf.WriteString("data")
//     binary.Write(buf, binary.LittleEndian, int32(len(data)*2))
//     binary.Write(buf, binary.LittleEndian, data)

//     return buf.Bytes()
// }
// func sendAudioClip(audioData []byte, timestamp string) error {
// 	req, err := http.NewRequest("POST", endpointURL, bytes.NewReader(audioData))
// 	if err != nil {
// 		return fmt.Errorf("failed to create request: %v", err)
// 	}

// 	req.Header.Set("Content-Type", "audio/wav")
// 	req.Header.Set("X-Timestamp", timestamp)

// 	client := &http.Client{Timeout: 30 * time.Second}
// 	resp, err := client.Do(req)
// 	if err != nil {
// 		return fmt.Errorf("failed to send audio: %v", err)
// 	}
// 	defer resp.Body.Close()

// 	if resp.StatusCode != http.StatusOK {
// 		return fmt.Errorf("server returned non-200 status: %d", resp.StatusCode)
// 	}

// 	return nil
// }

// func main() {
// 	logDir := "logs"
// 	if err := os.MkdirAll(logDir, 0755); err != nil {
// 		log.Fatalf("Failed to create log directory: %v", err)
// 	}

// 	logFile := filepath.Join(logDir, "audio_recorder.log")
// 	f, err := os.OpenFile(logFile, os.O_APPEND|os.O_CREATE|os.O_WRONLY, 0644)
// 	if err != nil {
// 		log.Fatalf("Failed to open log file: %v", err)
// 	}
// 	defer f.Close()
// 	log.SetOutput(f)

// 	recorder, err := NewAudioRecorder()
// 	if err != nil {
// 		log.Fatalf("Failed to initialize recorder: %v", err)
// 	}
// 	defer recorder.Close()

// 	for {
// 		startTime := time.Now()
// 		timestamp := startTime.Format(time.RFC3339)

// 		log.Printf("Starting recording at %s", timestamp)
// 		audioData, err := recorder.RecordClip()
// 		if err != nil {
// 			log.Printf("Recording failed: %v", err)
// 			time.Sleep(1 * time.Minute)
// 			continue
// 		}

// 		err = sendAudioClip(audioData, timestamp)
// 		if err != nil {
// 			log.Printf("Failed to send audio: %v", err)
// 			filename := fmt.Sprintf("backup_%s.wav", timestamp)
// 			os.WriteFile(filename, audioData, 0644)
// 		} else {
// 			log.Printf("Successfully sent audio clip from %s", timestamp)
// 		}

// 		audioData = nil
// 	}
// }

package main

import (
	"bytes"
	"encoding/binary"
	"fmt"
	"io"
	"log"
	"mime/multipart"
	"net/http"
	"os"
	"path/filepath"
	"time"

	"github.com/gordonklaus/portaudio"
)

const (
	sampleRate    = 44100
	channels      = 1
	bitsPerSample = 16
	bufferSize    = 1024
	recordTime    = 5 * time.Minute // Back to 5 minutes
)

type AudioRecorder struct {
	stream *portaudio.Stream
	data   []int16
}

func (ar *AudioRecorder) record(buffer []int16) error {
	for {
		err := ar.stream.Read()
		if err != nil {
			log.Println("Stream read error:", err)
			return fmt.Errorf("failed to read audio: %v", err)
		}

		// Append buffer contents to ar.data
		ar.data = append(ar.data, buffer...)
		log.Printf("Buffer read: %d samples, total data: %d, first sample: %d", len(buffer), len(ar.data), buffer[0])

		// Save when we hit the target duration
		if len(ar.data) >= sampleRate*int(recordTime.Seconds()) {
			log.Printf("Saving %d samples after %v", len(ar.data), recordTime)
			dataCopy := make([]int16, len(ar.data))
			copy(dataCopy, ar.data)
			go ar.saveToFile(dataCopy)
			ar.data = ar.data[:0]
		}
	}
}

func (ar *AudioRecorder) saveToFile(data []int16) {
	if len(data) == 0 {
		log.Println("No audio data recorded, skipping save.")
		return
	}

	filename := fmt.Sprintf("recordings/audio_%s.wav", time.Now().Format("20060102_150405"))
	log.Printf("Attempting to save to %s with %d samples", filename, len(data))
	file, err := os.Create(filename)
	if err != nil {
		log.Println("Error creating file:", err)
		return
	}
	defer file.Close()

	dataSize := uint32(len(data) * 2)
	writeWavHeader(file, dataSize, sampleRate, channels, bitsPerSample)

	for _, sample := range data {
		err := binary.Write(file, binary.LittleEndian, sample)
		if err != nil {
			log.Println("Error writing sample:", err)
			return
		}
	}

	log.Printf("Saved: %s with duration %.2f seconds", filename, float64(len(data))/sampleRate)
}

func writeWavHeader(file *os.File, dataSize uint32, sampleRate, channels, bitsPerSample int) {
	var chunkSize uint32 = 36 + dataSize
	var byteRate uint32 = uint32(sampleRate * channels * (bitsPerSample / 8))
	var blockAlign uint16 = uint16(channels * (bitsPerSample / 8))

	file.Write([]byte("RIFF"))
	binary.Write(file, binary.LittleEndian, chunkSize)
	file.Write([]byte("WAVE"))
	file.Write([]byte("fmt "))
	binary.Write(file, binary.LittleEndian, uint32(16))
	binary.Write(file, binary.LittleEndian, uint16(1))
	binary.Write(file, binary.LittleEndian, uint16(channels))
	binary.Write(file, binary.LittleEndian, uint32(sampleRate))
	binary.Write(file, binary.LittleEndian, byteRate)
	binary.Write(file, binary.LittleEndian, blockAlign)
	binary.Write(file, binary.LittleEndian, uint16(bitsPerSample))
	file.Write([]byte("data"))
	binary.Write(file, binary.LittleEndian, dataSize)
}

func uploadRecordings() {
	if _, err := os.Stat("recordings"); os.IsNotExist(err) {
		if err := os.MkdirAll("recordings", 0755); err != nil {
			log.Println("Error creating recordings directory:", err)
			return
		}
	}

	ticker := time.NewTicker(30 * time.Second)
	for range ticker.C {
		files, err := os.ReadDir("recordings")
		if err != nil {
			log.Println("Error reading recordings directory:", err)
			continue
		}

		for _, file := range files {
			if file.IsDir() || filepath.Ext(file.Name()) != ".wav" {
				continue
			}

			filePath := filepath.Join("recordings", file.Name())
			err := uploadFile(filePath)
			if err != nil {
				log.Printf("Error uploading file %s: %v", file.Name(), err)
				continue
			}

			if err := os.Remove(filePath); err != nil {
				log.Printf("Error removing file %s after upload: %v", file.Name(), err)
			} else {
				log.Printf("Successfully uploaded and removed: %s", file.Name())
			}
		}
	}
}

func uploadFile(filePath string) error {
	apiUrl := "http://localhost:8000/upload"
	file, err := os.Open(filePath)
	if err != nil {
		return fmt.Errorf("failed to open file: %v", err)
	}
	defer file.Close()

	var requestBody bytes.Buffer
	writer := multipart.NewWriter(&requestBody)
	part, err := writer.CreateFormFile("file", filepath.Base(filePath))
	if err != nil {
		return fmt.Errorf("failed to create form file: %v", err)
	}

	_, err = io.Copy(part, file)
	if err != nil {
		return fmt.Errorf("failed to copy file content: %v", err)
	}

	err = writer.Close()
	if err != nil {
		return fmt.Errorf("failed to close writer: %v", err)
	}

	request, err := http.NewRequest("POST", apiUrl, &requestBody)
	if err != nil {
		return fmt.Errorf("failed to create request: %v", err)
	}

	request.Header.Set("Content-Type", writer.FormDataContentType())
	client := &http.Client{}
	response, err := client.Do(request)
	if err != nil {
		return fmt.Errorf("failed to send request: %v", err)
	}
	defer response.Body.Close()

	if response.StatusCode != http.StatusOK {
		responseBody, _ := io.ReadAll(response.Body)
		return fmt.Errorf("upload failed with status %d: %s", response.StatusCode, string(responseBody))
	}

	return nil
}

func main() {
	if err := os.MkdirAll("recordings", 0755); err != nil {
		log.Fatal("Error creating recordings directory:", err)
	}

	err := portaudio.Initialize()
	if err != nil {
		log.Fatal("Failed to initialize PortAudio:", err)
	}
	defer portaudio.Terminate()

	buffer := make([]int16, bufferSize)
	inputStream, err := portaudio.OpenDefaultStream(1, 0, sampleRate, bufferSize, &buffer)
	if err != nil {
		log.Fatal("Failed to open audio stream:", err)
	}
	defer inputStream.Close()

	recorder := &AudioRecorder{
		stream: inputStream,
		data:   make([]int16, 0, sampleRate*int(recordTime.Seconds())+bufferSize),
	}

	go uploadRecordings()

	log.Printf("Starting recording at %s", time.Now().Format(time.RFC3339))
	err = inputStream.Start()
	if err != nil {
		log.Fatal("Failed to start audio stream:", err)
	}

	err = recorder.record(buffer)
	if err != nil {
		log.Fatal("Recording error:", err)
	}

	err = inputStream.Stop()
	if err != nil {
		log.Fatal("Failed to stop audio stream:", err)
	}
}