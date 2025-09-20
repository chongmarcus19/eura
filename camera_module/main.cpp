#include "include/FrameCapture.h"
#include <opencv2/opencv.hpp>
#include <iostream>
#include <string>
#include <cstdlib>
#include <csignal>
#include <memory>
#include <fstream>
#include <sstream>

// Global pointer for signal handling
std::unique_ptr<FrameCapture> g_frameCapture = nullptr;

/**
 * Load environment variables from .env file
 */
void loadEnvironmentFile(const std::string& envPath = "../.env") {
    std::ifstream file(envPath);
    if (!file.is_open()) {
        std::cerr << "Warning: Could not open .env file at " << envPath << std::endl;
        return;
    }
    
    std::string line;
    while (std::getline(file, line)) {
        // Skip empty lines and comments
        if (line.empty() || line[0] == '#') continue;
        
        // Find the = separator
        size_t equalPos = line.find('=');
        if (equalPos == std::string::npos) continue;
        
        std::string key = line.substr(0, equalPos);
        std::string value = line.substr(equalPos + 1);
        
        // Remove quotes if present
        if (value.length() >= 2 && value[0] == '"' && value[value.length()-1] == '"') {
            value = value.substr(1, value.length() - 2);
        }
        
        // Set environment variable
        #ifdef _WIN32
            _putenv_s(key.c_str(), value.c_str());
        #else
            setenv(key.c_str(), value.c_str(), 1);
        #endif
    }
}

/**
 * Get environment variable with default fallback
 */
std::string getEnvVar(const std::string& key, const std::string& defaultValue) {
    const char* env = std::getenv(key.c_str());
    return env ? std::string(env) : defaultValue;
}

/**
 * Signal handler for graceful shutdown
 */
void signalHandler(int signum) {
    std::cout << "\nInterrupt signal (" << signum << ") received. Shutting down gracefully..." << std::endl;
    
    if (g_frameCapture) {
        g_frameCapture.reset(); // This will call the destructor and release the camera
    }
    
    std::cout << "Cleanup completed. Exiting." << std::endl;
    exit(signum);
}

int main() {
    try {
        // Try to set OpenCV to use Windows native GUI backend
        cv::setUseOptimized(true);
        
        std::cout << "=== Mira AI Fashion Assistant - Camera Module ===" << std::endl;
        std::cout << "Starting up with default settings..." << std::endl;
        std::cout.flush();
    } catch (const std::exception& e) {
        std::cerr << "ERROR in startup: " << e.what() << std::endl;
        return 1;
    } catch (...) {
        std::cerr << "UNKNOWN ERROR in startup" << std::endl;
        return 1;
    }

    // Load environment variables from .env file
    loadEnvironmentFile();

    // Default parameters (now configurable via .env)
    int cameraIndex = 0;
    int frameWidth = 640;
    int frameHeight = 480;
    double targetFPS = 0.5;  // 0.5 FPS = 1 frame every 2 seconds
    int duration = 10;
    std::string outputDir = getEnvVar("FRAMES_OUTPUT_DIR", "../frames/");

    std::cout << "Using frames output directory: " << outputDir << std::endl;

    // Register signal handlers for graceful shutdown
    signal(SIGINT, signalHandler);
    signal(SIGTERM, signalHandler);

    try {
        g_frameCapture = std::make_unique<FrameCapture>(
            cameraIndex,
            frameWidth,
            frameHeight,
            targetFPS
        );

        std::cout << "Initializing camera..." << std::endl;
        if (!g_frameCapture->initialize()) {
            std::cerr << "Error: Failed to initialize camera" << std::endl;
            return 1;
        }

        auto resolution = g_frameCapture->getResolution();
        std::cout << "Camera ready! Resolution: " << resolution.first << "x" << resolution.second << std::endl;

        std::cout << std::endl << "Starting capture session..." << std::endl;
        std::cout << "Opening live preview window..." << std::endl;

        int framesCaptured = g_frameCapture->captureSession(
            duration,
            outputDir,
            "",
            true  // Enable built-in preview window
        );

        if (framesCaptured > 0) {
            std::cout << std::endl << "Capture completed successfully!" << std::endl;
            std::cout << "Total frames captured: " << framesCaptured << std::endl;
            std::cout << "Session ID: " << g_frameCapture->getCurrentSessionId() << std::endl;
            std::cout << "Frames saved to: " << outputDir << std::endl;
            return 0;
        } else {
            std::cerr << "Error: No frames were captured" << std::endl;
            return 1;
        }

    } catch (const std::exception& e) {
        std::cerr << "Exception occurred: " << e.what() << std::endl;
        return 1;
    } catch (...) {
        std::cerr << "Unknown exception occurred" << std::endl;
        return 1;
    }

    return 0;
}