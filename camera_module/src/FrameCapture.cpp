#include "../include/FrameCapture.h"
#include <iostream>
#include <iomanip>
#include <sstream>
#include <filesystem>
#include <thread>
#include <ctime>
#include <fstream>
#include <cstdio>
#include <cstdlib>

FrameCapture::FrameCapture(int cameraIndex, int frameWidth, int frameHeight, double targetFPS)
    : cameraIndex_(cameraIndex)
    , frameWidth_(frameWidth)
    , frameHeight_(frameHeight)
    , targetFPS_(targetFPS)
    , initialized_(false)
    , currentSessionId_("")
    , shouldStopSaveThread_(false)
{
    std::cout << "FrameCapture initialized with camera " << cameraIndex_ 
              << ", resolution " << frameWidth_ << "x" << frameHeight_ 
              << ", target FPS: " << targetFPS_ << std::endl;
              
    // Start background frame save thread
    frameSaveThread_ = std::thread(&FrameCapture::frameSaveWorker, this);
}

FrameCapture::~FrameCapture() {
    // Signal the background thread to stop
    shouldStopSaveThread_ = true;
    
    // Wait for the thread to finish
    if (frameSaveThread_.joinable()) {
        frameSaveThread_.join();
    }
    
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

int FrameCapture::captureSession(int durationSeconds, const std::string& outputDir, const std::string& sessionId, bool showPreview) {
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

    // Clear previous frames from directory before starting new session
    std::cout << "Clearing previous frames from directory: " << outputDir << std::endl;
    if (clearFramesDirectory(outputDir)) {
        std::cout << "Previous frames cleared successfully." << std::endl;
    } else {
        std::cout << "Warning: Could not clear some previous frames." << std::endl;
    }

    std::cout << "Starting capture session: " << currentSessionId_ << std::endl;
    std::cout << "Duration: " << durationSeconds << " seconds" << std::endl;
    std::cout << "Target FPS: " << targetFPS_ << std::endl;
    std::cout << "Output directory: " << outputDir << std::endl;
    if (showPreview) {
        std::cout << "Live preview: Press ESC or 'q' to stop early" << std::endl;
    } else {
        std::cout << "Press Ctrl+C to stop early" << std::endl;
    }

    // Create preview window if requested
    if (showPreview) {
        try {
            cv::namedWindow("Mira Camera Preview", cv::WINDOW_NORMAL | cv::WINDOW_KEEPRATIO);
            cv::resizeWindow("Mira Camera Preview", 640, 480);
            std::cout << "Preview window created successfully" << std::endl;
        } catch (const std::exception& e) {
            std::cerr << "Warning: Could not create preview window (" << e.what() << "). Continuing without preview." << std::endl;
            showPreview = false; // Disable preview for this session
        }
    }

    int framesCaptured = 0;
    const double frameInterval = 1.0 / targetFPS_; // Time between frames in seconds
    auto startTime = std::chrono::steady_clock::now();
    auto endTime = startTime + std::chrono::seconds(durationSeconds);
    auto nextFrameTime = startTime;

    cv::Mat frame;
    int consecutiveFrameDisplays = 0;

    while (std::chrono::steady_clock::now() < endTime) {
        // Read frame from camera continuously for preview
        if (!camera_.read(frame) || frame.empty()) {
            std::cerr << "Warning: Failed to read frame" << std::endl;
            continue;
        }

        // Show console-based "preview" when GUI preview is disabled
        if (!showPreview) {
            consecutiveFrameDisplays++;
            if (consecutiveFrameDisplays % 10 == 0) { // Update every 10 frames read (not captured)
                auto elapsed = std::chrono::duration_cast<std::chrono::seconds>(
                    std::chrono::steady_clock::now() - startTime).count();
                std::cout << "\rLive: " << elapsed << "s/" << durationSeconds 
                         << "s | Frames captured: " << framesCaptured 
                         << " | Camera: OK" << std::flush;
            }
        }

        // Show preview window
        if (showPreview) {
            try {
                // Add overlay text with session info
                cv::Mat displayFrame = frame.clone();
                
                // Add session info overlay
                std::string sessionText = "Session: " + currentSessionId_;
                std::string framesText = "Frames: " + std::to_string(framesCaptured);
                auto elapsed = std::chrono::duration_cast<std::chrono::seconds>(
                    std::chrono::steady_clock::now() - startTime).count();
                std::string timeText = "Time: " + std::to_string(elapsed) + "s / " + std::to_string(durationSeconds) + "s";
                
                cv::putText(displayFrame, sessionText, cv::Point(10, 30), 
                           cv::FONT_HERSHEY_SIMPLEX, 0.7, cv::Scalar(0, 255, 0), 2);
                cv::putText(displayFrame, framesText, cv::Point(10, 60), 
                           cv::FONT_HERSHEY_SIMPLEX, 0.7, cv::Scalar(0, 255, 0), 2);
                cv::putText(displayFrame, timeText, cv::Point(10, 90), 
                           cv::FONT_HERSHEY_SIMPLEX, 0.7, cv::Scalar(0, 255, 0), 2);
                cv::putText(displayFrame, "Press ESC or 'q' to stop", cv::Point(10, frame.rows - 20), 
                           cv::FONT_HERSHEY_SIMPLEX, 0.6, cv::Scalar(0, 255, 255), 2);

                cv::imshow("Mira Camera Preview", displayFrame);
                
                // Check for user input (ESC or 'q' to quit)
                int key = cv::waitKey(1) & 0xFF;
                if (key == 27 || key == 'q' || key == 'Q') { // ESC or q
                    std::cout << "\nStopping capture early due to user input..." << std::endl;
                    break;
                }
            } catch (const std::exception& e) {
                std::cerr << "Warning: Preview window error (" << e.what() << "). Disabling preview." << std::endl;
                showPreview = false; // Disable preview for the rest of the session
            }
        }

        auto currentTime = std::chrono::steady_clock::now();

        // Check if it's time to capture the next frame
        if (currentTime >= nextFrameTime) {
            framesCaptured++;
            
            // Generate filename and queue frame for background saving
            std::string filename = generateFilename(currentSessionId_, framesCaptured, "front");
            std::string filepath = outputDir + "/" + filename;

            // Queue the frame for async saving (non-blocking)
            saveFrameAsync(frame, filepath, filename, framesCaptured);
            
            // Show immediate feedback (before actual save completes)
            if (showPreview) {
                std::cout << "Queued frame " << framesCaptured << " for saving..." << std::endl;
            } else {
                // For console mode, show progress on new line occasionally
                if (framesCaptured % 3 == 0) {
                    std::cout << "Queued frame " << framesCaptured << " for saving..." << std::endl;
                }
            }

            // Calculate next frame time (fix type mismatch for MSVC)
            nextFrameTime = currentTime + std::chrono::duration_cast<std::chrono::steady_clock::duration>(
                std::chrono::duration<double>(frameInterval)
            );
        }

        // Very small sleep to prevent busy waiting but keep preview smooth
        std::this_thread::sleep_for(std::chrono::milliseconds(showPreview ? 1 : 10));
    }

    // Close preview window
    if (showPreview) {
        try {
            cv::destroyWindow("Mira Camera Preview");
        } catch (...) {
            // Ignore cleanup errors
        }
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

bool FrameCapture::clearFramesDirectory(const std::string& outputDir) {
    try {
        std::filesystem::path dirPath(outputDir);
        
        // Check if directory exists
        if (!std::filesystem::exists(dirPath)) {
            std::cout << "Frames directory doesn't exist, nothing to clear." << std::endl;
            return true;
        }
        
        if (!std::filesystem::is_directory(dirPath)) {
            std::cerr << "Error: " << outputDir << " is not a directory" << std::endl;
            return false;
        }
        
        int filesRemoved = 0;
        
        // Remove all files in the directory
        for (const auto& entry : std::filesystem::directory_iterator(dirPath)) {
            if (entry.is_regular_file()) {
                try {
                    std::filesystem::remove(entry.path());
                    filesRemoved++;
                } catch (const std::exception& e) {
                    std::cerr << "Warning: Could not remove file " << entry.path() 
                             << " - " << e.what() << std::endl;
                }
            }
        }
        
        std::cout << "Cleared frames directory: " << filesRemoved << " files removed" << std::endl;
        return true;
        
    } catch (const std::exception& e) {
        std::cerr << "Error clearing frames directory: " << e.what() << std::endl;
        return false;
    }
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

        // Get Python script path from environment variable
        const char* scriptPath = std::getenv("CONVERT_SCRIPT_PATH");
        std::string convertScript = scriptPath ? scriptPath : "convert_frame.py";

        // Use Python script to save as JPEG with codec support
        std::string command = "python " + convertScript + " " + 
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

void FrameCapture::saveFrameAsync(const cv::Mat& frame, const std::string& filepath, 
                                 const std::string& filename, int frameNumber) {
    // Create a task for the background thread
    FrameSaveTask task;
    task.frame = frame.clone();  // Important: clone the frame data
    task.filepath = filepath;
    task.filename = filename;
    task.frameNumber = frameNumber;
    
    // Add to queue (thread-safe)
    {
        std::lock_guard<std::mutex> lock(queueMutex_);
        frameSaveQueue_.push(task);
    }
}

void FrameCapture::frameSaveWorker() {
    while (!shouldStopSaveThread_) {
        FrameSaveTask task;
        bool hasTask = false;
        
        // Check if there's a task to process
        {
            std::lock_guard<std::mutex> lock(queueMutex_);
            if (!frameSaveQueue_.empty()) {
                task = frameSaveQueue_.front();
                frameSaveQueue_.pop();
                hasTask = true;
            }
        }
        
        if (hasTask) {
            // Process the frame save in background
            if (saveFrameAtomic(task.frame, task.filepath)) {
                std::cout << "Captured frame " << task.frameNumber << ": " << task.filename << std::endl;
            } else {
                std::cerr << "Warning: Failed to save frame " << task.frameNumber << std::endl;
            }
        } else {
            // No task, sleep briefly
            std::this_thread::sleep_for(std::chrono::milliseconds(10));
        }
    }
}