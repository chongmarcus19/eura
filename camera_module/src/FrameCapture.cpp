#include "../include/FrameCapture.h"
#include <iostream>
#include <iomanip>
#include <sstream>
#include <filesystem>
#include <thread>
#include <ctime>
#include <fstream>
#include <cstdio>

FrameCapture::FrameCapture(int cameraIndex, int frameWidth, int frameHeight, double targetFPS)
    : cameraIndex_(cameraIndex)
    , frameWidth_(frameWidth)
    , frameHeight_(frameHeight)
    , targetFPS_(targetFPS)
    , initialized_(false)
    , currentSessionId_("")
{
    std::cout << "FrameCapture initialized with camera " << cameraIndex_ 
              << ", resolution " << frameWidth_ << "x" << frameHeight_ 
              << ", target FPS: " << targetFPS_ << std::endl;
}

FrameCapture::~FrameCapture() {
    if (camera_.isOpened()) {
        camera_.release();
        std::cout << "Camera released." << std::endl;
    }
}

bool FrameCapture::initialize() {
    try {
        // Open camera
        camera_.open(cameraIndex_);
        
        if (!camera_.isOpened()) {
            std::cerr << "Error: Cannot open camera " << cameraIndex_ << std::endl;
            return false;
        }

        // Set camera properties
        camera_.set(cv::CAP_PROP_FRAME_WIDTH, frameWidth_);
        camera_.set(cv::CAP_PROP_FRAME_HEIGHT, frameHeight_);
        camera_.set(cv::CAP_PROP_FPS, 30); // Set camera FPS high, we'll control capture rate

        // Verify settings
        int actualWidth = static_cast<int>(camera_.get(cv::CAP_PROP_FRAME_WIDTH));
        int actualHeight = static_cast<int>(camera_.get(cv::CAP_PROP_FRAME_HEIGHT));
        double actualFPS = camera_.get(cv::CAP_PROP_FPS);

        std::cout << "Camera initialized successfully:" << std::endl;
        std::cout << "  Actual resolution: " << actualWidth << "x" << actualHeight << std::endl;
        std::cout << "  Camera FPS: " << actualFPS << std::endl;
        std::cout << "  Target capture rate: " << targetFPS_ << " FPS" << std::endl;

        // Test capture a frame to ensure camera is working
        cv::Mat testFrame;
        if (!camera_.read(testFrame) || testFrame.empty()) {
            std::cerr << "Error: Cannot read from camera" << std::endl;
            camera_.release();
            return false;
        }

        initialized_ = true;
        return true;

    } catch (const std::exception& e) {
        std::cerr << "Exception during camera initialization: " << e.what() << std::endl;
        return false;
    }
}

int FrameCapture::captureSession(int durationSeconds, const std::string& outputDir, const std::string& sessionId) {
    if (!initialized_ || !camera_.isOpened()) {
        std::cerr << "Error: Camera not initialized" << std::endl;
        return 0;
    }

    // Generate session ID if not provided
    currentSessionId_ = sessionId.empty() ? generateSessionId() : sessionId;
    
    // Ensure output directory exists
    if (!ensureDirectoryExists(outputDir)) {
        std::cerr << "Error: Cannot create output directory: " << outputDir << std::endl;
        return 0;
    }

    std::cout << "Starting capture session: " << currentSessionId_ << std::endl;
    std::cout << "Duration: " << durationSeconds << " seconds" << std::endl;
    std::cout << "Target FPS: " << targetFPS_ << std::endl;
    std::cout << "Output directory: " << outputDir << std::endl;

    int framesCaptured = 0;
    const double frameInterval = 1.0 / targetFPS_; // Time between frames in seconds
    auto startTime = std::chrono::steady_clock::now();
    auto endTime = startTime + std::chrono::seconds(durationSeconds);
    auto nextFrameTime = startTime;

    cv::Mat frame;

    while (std::chrono::steady_clock::now() < endTime) {

        auto currentTime = std::chrono::steady_clock::now();

        // Check if it's time for the next frame
        if (currentTime >= nextFrameTime) {
            // Read frame from camera
            if (!camera_.read(frame) || frame.empty()) {
                std::cerr << "Warning: Failed to read frame " << framesCaptured + 1 << std::endl;
                continue;
            }

            // Generate filename and save frame
            std::string filename = generateFilename(currentSessionId_, framesCaptured + 1, "front");
            std::string filepath = outputDir + "/" + filename;

            if (saveFrameAtomic(frame, filepath)) {
                framesCaptured++;
                std::cout << "Captured frame " << framesCaptured << ": " << filename << std::endl;
            } else {
                std::cerr << "Warning: Failed to save frame " << framesCaptured + 1 << std::endl;
            }

            // Calculate next frame time (fix type mismatch for MSVC)
            nextFrameTime = currentTime + std::chrono::duration_cast<std::chrono::steady_clock::duration>(
                std::chrono::duration<double>(frameInterval)
            );
        }

        // Small sleep to prevent busy waiting
        std::this_thread::sleep_for(std::chrono::milliseconds(10));
    }

    auto actualDuration = std::chrono::duration_cast<std::chrono::milliseconds>(
        std::chrono::steady_clock::now() - startTime).count();

    std::cout << "Capture session completed:" << std::endl;
    std::cout << "  Session ID: " << currentSessionId_ << std::endl;
    std::cout << "  Frames captured: " << framesCaptured << std::endl;
    std::cout << "  Actual duration: " << actualDuration / 1000.0 << " seconds" << std::endl;
    std::cout << "  Average FPS: " << (framesCaptured / (actualDuration / 1000.0)) << std::endl;

    return framesCaptured;
}

bool FrameCapture::captureSingleFrame(const std::string& outputDir, const std::string& sessionId,
                                     int frameNumber, const std::string& angle) {
    if (!initialized_ || !camera_.isOpened()) {
        std::cerr << "Error: Camera not initialized" << std::endl;
        return false;
    }

    if (!ensureDirectoryExists(outputDir)) {
        std::cerr << "Error: Cannot create output directory: " << outputDir << std::endl;
        return false;
    }

    // Generate session ID if empty
    std::string actualSessionId = sessionId.empty() ? generateSessionId() : sessionId;

    cv::Mat frame;
    if (!camera_.read(frame) || frame.empty()) {
        std::cerr << "Error: Failed to read frame from camera" << std::endl;
        return false;
    }

    std::string filename = generateFilename(actualSessionId, frameNumber, angle);
    std::string filepath = outputDir + "/" + filename;

    return saveFrameAtomic(frame, filepath);
}

bool FrameCapture::isReady() const {
    return initialized_ && camera_.isOpened();
}

std::pair<int, int> FrameCapture::getResolution() const {
    if (!isReady()) {
        return {0, 0};
    }
    
    int width = static_cast<int>(camera_.get(cv::CAP_PROP_FRAME_WIDTH));
    int height = static_cast<int>(camera_.get(cv::CAP_PROP_FRAME_HEIGHT));
    return {width, height};
}

void FrameCapture::setTargetFPS(double fps) {
    if (fps > 0 && fps <= 30) {
        targetFPS_ = fps;
        std::cout << "Target FPS set to: " << targetFPS_ << std::endl;
    } else {
        std::cerr << "Warning: Invalid FPS value: " << fps << ". Using default." << std::endl;
    }
}

std::string FrameCapture::getCurrentSessionId() const {
    return currentSessionId_;
}

std::string FrameCapture::generateSessionId() {
    auto now = std::chrono::system_clock::now();
    auto time_t = std::chrono::system_clock::to_time_t(now);
    auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(
        now.time_since_epoch()) % 1000;

    std::stringstream ss;
    ss << "session_" << std::put_time(std::localtime(&time_t), "%Y%m%d_%H%M%S")
       << "_" << std::setfill('0') << std::setw(3) << ms.count();
    
    return ss.str();
}

std::string FrameCapture::generateFilename(const std::string& sessionId, int frameNumber, 
                                          const std::string& angle) {
    std::stringstream ss;
    ss << sessionId << "_frame_" << std::setfill('0') << std::setw(4) << frameNumber
       << "_" << angle << "_" << getCurrentTimestamp() << ".jpg";
    
    return ss.str();
}

bool FrameCapture::saveFrameAtomic(const cv::Mat& frame, const std::string& filepath) {
    if (frame.empty()) {
        std::cerr << "Error: Cannot save empty frame" << std::endl;
        return false;
    }

    try {
        // Create temporary filename for the final image
        std::string tempFilepath = filepath + ".tmp";

        // Use Python script to save as JPEG with codec support
        std::string command = "python convert_frame.py " + 
                             std::to_string(frame.cols) + " " +
                             std::to_string(frame.rows) + " " +
                             "jpeg \"" + tempFilepath + "\"";
        
        // Execute Python script and pass frame data via stdin
        FILE* pipe = _popen(command.c_str(), "wb");
        if (!pipe) {
            std::cerr << "Error: Could not execute Python converter" << std::endl;
            return false;
        }
        
        // Write raw BGR data to Python script's stdin
        size_t bytes_written = fwrite(frame.data, 1, frame.total() * frame.elemSize(), pipe);
        int exit_code = _pclose(pipe);
        
        if (exit_code != 0 || bytes_written != frame.total() * frame.elemSize()) {
            std::cerr << "Error: Python conversion failed (exit code: " << exit_code << ")" << std::endl;
            return false;
        }

        // Atomic rename from temp to final filename
        std::filesystem::rename(tempFilepath, filepath);
        
        return true;

    } catch (const std::exception& e) {
        std::cerr << "Exception during frame save: " << e.what() << std::endl;
        
        // Clean up temp file if it exists
        try {
            std::filesystem::remove(filepath + ".tmp");
        } catch (...) {
            // Ignore cleanup errors
        }
        
        return false;
    }
}

bool FrameCapture::ensureDirectoryExists(const std::string& path) {
    try {
        std::filesystem::path dirPath(path);
        if (!std::filesystem::exists(dirPath)) {
            return std::filesystem::create_directories(dirPath);
        }
        return std::filesystem::is_directory(dirPath);
    } catch (const std::exception& e) {
        std::cerr << "Error creating directory " << path << ": " << e.what() << std::endl;
        return false;
    }
}

std::string FrameCapture::getCurrentTimestamp() {
    auto now = std::chrono::system_clock::now();
    auto time_t = std::chrono::system_clock::to_time_t(now);
    auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(
        now.time_since_epoch()) % 1000;

    std::stringstream ss;
    ss << std::put_time(std::localtime(&time_t), "%Y%m%d_%H%M%S")
       << "_" << std::setfill('0') << std::setw(3) << ms.count();
    
    return ss.str();
}