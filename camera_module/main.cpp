#include "include/FrameCapture.h"
#include <iostream>
#include <string>
#include <cstdlib>
#include <csignal>
#include <memory>

// Global pointer for signal handling
std::unique_ptr<FrameCapture> g_frameCapture = nullptr;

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

/**
 * Print usage information
 */
void printUsage(const char* programName) {
    std::cout << "Mira AI Fashion Assistant - Camera Module" << std::endl;
    std::cout << "=========================================" << std::endl;
    std::cout << std::endl;
    std::cout << "Usage: " << programName << " [OPTIONS]" << std::endl;
    std::cout << std::endl;
    std::cout << "Options:" << std::endl;
    std::cout << "  -h, --help              Show this help message" << std::endl;
    std::cout << "  -c, --camera INDEX      Camera index (default: 0)" << std::endl;
    std::cout << "  -w, --width WIDTH       Frame width (default: 640)" << std::endl;
    std::cout << "  -h, --height HEIGHT     Frame height (default: 480)" << std::endl;
    std::cout << "  -f, --fps FPS           Target FPS (default: 2.5)" << std::endl;
    std::cout << "  -d, --duration SECONDS  Capture duration (default: 10)" << std::endl;
    std::cout << "  -o, --output DIR        Output directory (default: ../frames/)" << std::endl;
    std::cout << "  -s, --session ID        Session ID (auto-generated if not provided)" << std::endl;
    std::cout << "  --single                Capture single frame only" << std::endl;
    std::cout << "  --test                  Test camera initialization only" << std::endl;
    std::cout << std::endl;
    std::cout << "Examples:" << std::endl;
    std::cout << "  " << programName << "                    # Basic capture with defaults" << std::endl;
    std::cout << "  " << programName << " --fps 3 --duration 15    # 3 FPS for 15 seconds" << std::endl;
    std::cout << "  " << programName << " --test                   # Test camera only" << std::endl;
    std::cout << "  " << programName << " --single --output ./test/ # Single frame capture" << std::endl;
}

/**
 * Parse command line arguments
 */
struct Config {
    int cameraIndex = 0;
    int frameWidth = 640;
    int frameHeight = 480;
    double targetFPS = 2.5;
    int duration = 10;
    std::string outputDir = "../frames/";
    std::string sessionId = "";
    bool singleFrame = false;
    bool testOnly = false;
    bool showHelp = false;
};

Config parseArguments(int argc, char* argv[]) {
    Config config;
    
    for (int i = 1; i < argc; i++) {
        std::string arg = argv[i];
        
        if (arg == "-h" || arg == "--help") {
            config.showHelp = true;
        } else if ((arg == "-c" || arg == "--camera") && i + 1 < argc) {
            config.cameraIndex = std::atoi(argv[++i]);
        } else if ((arg == "-w" || arg == "--width") && i + 1 < argc) {
            config.frameWidth = std::atoi(argv[++i]);
        } else if ((arg == "--height") && i + 1 < argc) {
            config.frameHeight = std::atoi(argv[++i]);
        } else if ((arg == "-f" || arg == "--fps") && i + 1 < argc) {
            config.targetFPS = std::atof(argv[++i]);
        } else if ((arg == "-d" || arg == "--duration") && i + 1 < argc) {
            config.duration = std::atoi(argv[++i]);
        } else if ((arg == "-o" || arg == "--output") && i + 1 < argc) {
            config.outputDir = argv[++i];
        } else if ((arg == "-s" || arg == "--session") && i + 1 < argc) {
            config.sessionId = argv[++i];
        } else if (arg == "--single") {
            config.singleFrame = true;
        } else if (arg == "--test") {
            config.testOnly = true;
        } else {
            std::cerr << "Unknown argument: " << arg << std::endl;
        }
    }
    
    return config;
}

int main() {
    std::cout << "DEBUG: Program starting..." << std::endl;
    std::cout.flush();
    std::cout << "=== Mira AI Fashion Assistant - Camera Module ===" << std::endl;
    std::cout << "Starting up with default settings..." << std::endl;
    std::cout.flush();

    // Default parameters
    int cameraIndex = 0;
    int frameWidth = 640;
    int frameHeight = 480;
    double targetFPS = 2.5;
    int duration = 10;
    std::string outputDir = "../frames/";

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
        std::cout << "Press Ctrl+C to stop early" << std::endl;

        int framesCaptured = g_frameCapture->captureSession(
            duration,
            outputDir,
            ""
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