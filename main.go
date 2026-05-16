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
	"os/exec"
	"path/filepath"
	"time"

	"github.com/gordonklaus/portaudio"
)

const (
	sampleRate    = 44100
	channels      = 1
	bitsPerSample = 16
	bufferSize    = 1024
	recordTime    = 5 * time.Minute // 5 minutes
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

		ar.data = append(ar.data, buffer...)
		log.Printf("Buffer read: %d samples, total data: %d, first sample: %d", len(buffer), len(ar.data), buffer[0])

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

	// Temporary WAV file
	tempWav := fmt.Sprintf("recordings/temp_audio_%s.wav", time.Now().Format("20060102_150405"))
	finalMp3 := fmt.Sprintf("recordings/audio_%s.mp3", time.Now().Format("20060102_150405"))

	// Save as WAV first
	log.Printf("Saving temp WAV to %s with %d samples", tempWav, len(data))
	file, err := os.Create(tempWav)
	if err != nil {
		log.Println("Error creating WAV file:", err)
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

	// Convert WAV to MP3 using FFmpeg
	err = convertWavToMp3(tempWav, finalMp3)
	if err != nil {
		log.Println("Error converting to MP3:", err)
		return
	}

	// Clean up temporary WAV file
	err = os.Remove(tempWav)
	if err != nil {
		log.Println("Error removing temp WAV file:", err)
	}

	log.Printf("Saved: %s with duration %.2f seconds", finalMp3, float64(len(data))/sampleRate)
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

func convertWavToMp3(wavPath, mp3Path string) error {
	cmd := exec.Command("ffmpeg", "-i", wavPath, "-acodec", "mp3", "-ab", "192k", mp3Path)
	cmd.Stderr = os.Stderr // Log FFmpeg errors
	err := cmd.Run()
	if err != nil {
		return fmt.Errorf("ffmpeg conversion failed: %v", err)
	}
	return nil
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
			if file.IsDir() || filepath.Ext(file.Name()) != ".mp3" { // Changed to .mp3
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