#include "include/FrameCapture.h"
#include <opencv2/opencv.hpp>
#include <iostream>
#include <string>
#include <cstdlib>
#include <csignal>
#include <memory>
#include <fstream>
#include <filesystem>
#include <vector>

// Global pointer for signal handling - initialize to null
FrameCapture* g_frameCapture = nullptr;

/**
 * Load environment variables from .env file
 */
void loadEnvironmentFile(const std::string& envPath = ".env") {
    std::vector<std::string> searchPaths = {
        envPath,           // Current directory
        "../" + envPath,   // Parent directory (Mira root)
        "../../" + envPath // Grandparent directory (just in case)
    };
    
    std::ifstream file;
    std::string usedPath;
    
    // Try each path until we find the .env file
    for (const auto& path : searchPaths) {
        file.open(path);
        if (file.is_open()) {
            usedPath = path;
            std::cout << "Found .env file at: " << path << std::endl;
            break;
        }
    }
    
    if (!file.is_open()) {
        std::cerr << "Warning: Could not find .env file in any of the expected locations" << std::endl;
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
 * Run clothing segmentation on captured frames
 */
bool runClothingSegmentation() {
    // Get Python script path from environment variable
    const char* envScriptPath = std::getenv("CLOTHING_SEGMENTATION_SCRIPT");
    std::string pythonScript = envScriptPath ? envScriptPath : "mira_clothing_pipeline.py";
    
    // Try different paths for the Python script
    std::vector<std::string> searchPaths = {
        pythonScript,                    // Current directory
        "../" + pythonScript,           // Parent directory
        "../../" + pythonScript,        // Grandparent directory (project root)
        "../../../" + pythonScript      // Great-grandparent (just in case)
    };
    
    std::string actualScriptPath;
    for (const auto& path : searchPaths) {
        if (std::filesystem::exists(path)) {
            actualScriptPath = path;
            pythonScript = path;
            break;
        }
    }
    
    if (actualScriptPath.empty()) {
        std::cerr << "Warning: Clothing segmentation script not found in any expected location" << std::endl;
        std::cerr << "Searched for: " << pythonScript << std::endl;
        std::cerr << "Skipping clothing segmentation step." << std::endl;
        return false;
    }
    
    std::cout << "Found clothing segmentation script at: " << actualScriptPath << std::endl;
    
    std::cout << "🧥 Launching clothing segmentation analysis..." << std::endl;
    
    // Get the directory of the Python script to set as working directory
    std::filesystem::path scriptPath(pythonScript);
    std::string workingDir = std::filesystem::absolute(scriptPath.parent_path()).string();
    if (workingDir.empty()) {
        workingDir = ".";  // Current directory if no path specified
    }
    
    std::cout << "Working directory: " << workingDir << std::endl;
    
    // Get configuration from environment variables
    const char* envSamModel = std::getenv("SAM_MODEL_TYPE");
    const char* envTransparency = std::getenv("USE_TRANSPARENCY");
    const char* envFramesDir = std::getenv("FRAMES_OUTPUT_DIR");
    const char* envOutputDir = std::getenv("CLOTHING_OUTPUT_DIR");
    
    std::string samModel = envSamModel ? envSamModel : "vit_b";
    std::string framesDir = envFramesDir ? envFramesDir : "frames";
    std::string outputDir = envOutputDir ? envOutputDir : "clothing_analysis";
    bool useTransparency = envTransparency ? (std::string(envTransparency) != "false") : true;
    
    // Get Python executable from environment
    const char* envPythonExe = std::getenv("PYTHON_EXECUTABLE");
    std::string pythonExe = envPythonExe ? envPythonExe : "python";
    
    // Create Python command with parameters
    std::string pythonCommand;
#ifdef _WIN32
    pythonCommand = "cd /d \"" + workingDir + "\" && \"" + pythonExe + "\" \"" + pythonScript + "\"";
#else
    pythonCommand = "cd \"" + workingDir + "\" && \"" + pythonExe + "\" \"" + pythonScript + "\"";
#endif
    
    // Add command line arguments
    pythonCommand += " --frames-dir \"" + framesDir + "\"";
    pythonCommand += " --output-dir \"" + outputDir + "\"";
    pythonCommand += " --sam-model " + samModel;
    if (!useTransparency) {
        pythonCommand += " --no-transparency";
    }
    
    // Add test mode if enabled
    const char* envTestMode = std::getenv("TEST_MODE");
    if (envTestMode && (std::string(envTestMode) == "true" || std::string(envTestMode) == "1")) {
        pythonCommand += " --max-frames 1";
        std::cout << "🧪 TEST MODE: Processing only 1 frame for clothing segmentation" << std::endl;
    }
    
    std::cout << "Executing clothing segmentation: " << pythonCommand << std::endl;
    
    // Execute Python script
    int result = system(pythonCommand.c_str());
    
    if (result == 0) {
        std::cout << "✅ Clothing segmentation completed successfully!" << std::endl;
        return true;
    } else {
        std::cout << "⚠️ Clothing segmentation encountered an issue (exit code: " << result << ")" << std::endl;
        std::cout << "Continuing with fashion analysis..." << std::endl;
        return false;
    }
}

/**
 * Call Python script to analyze captured frames
 */
bool runFashionAnalysis() {
    // Get Python script path from environment variable
    const char* envScriptPath = std::getenv("FASHION_ANALYSIS_SCRIPT");
    std::string pythonScript = envScriptPath ? envScriptPath : "mira_fashion_analysis.py";
    
    // Check if Python script exists
    if (!std::filesystem::exists(pythonScript)) {
        std::cerr << "Error: Python analysis script not found: " << pythonScript << std::endl;
        return false;
    }
    
    std::cout << "Launching Mira's fashion analysis..." << std::endl;
    
    // Get the directory of the Python script to set as working directory
    std::filesystem::path scriptPath(pythonScript);
    std::string workingDir = scriptPath.parent_path().string();
    if (workingDir.empty()) {
        workingDir = ".";  // Current directory if no path specified
    }
    
    // Get Python executable from environment
    const char* envPythonExe = std::getenv("PYTHON_EXECUTABLE");
    std::string pythonExe = envPythonExe ? envPythonExe : "python";
    
    // Create Python command with working directory change
    std::string pythonCommand;
#ifdef _WIN32
    pythonCommand = "cd /d \"" + workingDir + "\" && \"" + pythonExe + "\" \"" + pythonScript + "\"";
#else
    pythonCommand = "cd \"" + workingDir + "\" && \"" + pythonExe + "\" \"" + pythonScript + "\"";
#endif
    
    // Execute Python script
    int result = system(pythonCommand.c_str());
    
    if (result == 0) {
        std::cout << "Fashion analysis completed successfully!" << std::endl;
        return true;
    } else {
        std::cout << "Fashion analysis encountered an error (exit code: " << result << ")" << std::endl;
        return false;
    }
}

/**
 * Run person detection without preview window
 * Returns true if person is detected, false otherwise
 */
bool runPersonDetection() {
    std::cout << "=== Person Detection ===" << std::endl;
    std::cout << "🔍 Running background person detection (no preview window)..." << std::endl;
    
    // Get configuration from environment variables
    const char* envCameraId = std::getenv("CAMERA_ID");
    const char* envConfidence = std::getenv("DETECTION_CONFIDENCE");
    const char* envWaitTime = std::getenv("MAX_WAIT_TIME");
    
    std::string cameraId = envCameraId ? envCameraId : "0";
    std::string confidence = envConfidence ? envConfidence : "0.5";
    std::string waitTime = envWaitTime ? envWaitTime : "30";
    
    // Create Python command for background detection
    std::string pythonScript = "mira_person_detection_check.py";
    const char* envRootDir = std::getenv("MIRA_ROOT_DIR");
    std::string workingDir = envRootDir ? envRootDir : ".";
    const char* envPythonExe = std::getenv("PYTHON_EXECUTABLE");
    std::string pythonExe = envPythonExe ? envPythonExe : "python";
    std::string pythonCommand;
    
#ifdef _WIN32
    pythonCommand = "cd /d \"" + workingDir + "\" && \"" + pythonExe + "\" \"" + pythonScript + "\" --camera " + cameraId + 
                   " --confidence " + confidence + " --max-wait " + waitTime;
#else
    pythonCommand = "cd \"" + workingDir + "\" && \"" + pythonExe + "\" \"" + pythonScript + "\" --camera " + cameraId + 
                   " --confidence " + confidence + " --max-wait " + waitTime;
#endif
    
    std::cout << "Executing background detection: " << pythonCommand << std::endl;
    
    // Execute Python script
    int result = system(pythonCommand.c_str());
    
    if (result == 0) {
        std::cout << "✅ Person detected successfully!" << std::endl;
        return true;
    } else {
        std::cout << "❌ Person detection failed or no person found (exit code: " << result << ")" << std::endl;
        return false;
    }
}

/**
 * Signal handler for graceful shutdown
 */
void signalHandler(int signum) {
    std::cout << "\nInterrupt signal (" << signum << ") received. Shutting down gracefully..." << std::endl;
    
    if (g_frameCapture != nullptr) {
        delete g_frameCapture; // Clean up raw pointer
        g_frameCapture = nullptr;
    }
    
    std::cout << "Cleanup completed. Exiting." << std::endl;
    exit(signum);
}

int main() {
    printf("Program started!\n");
    fflush(stdout);
    
    std::cout << "=== Mira AI Fashion Assistant - Camera Module ===" << std::endl;
    std::cout << "Starting up..." << std::endl;

    // Load environment variables from .env file
    loadEnvironmentFile();

    // Default parameters (now configurable via .env)
    int cameraIndex = 0;
    int frameWidth = 640;
    int frameHeight = 480;
    double targetFPS = 0.5;  // 0.5 FPS = 1 frame every 2 seconds
    // Check for test mode
    const char* envTestMode = std::getenv("TEST_MODE");
    bool testMode = envTestMode && (std::string(envTestMode) == "true" || std::string(envTestMode) == "1");
    
    int duration = testMode ? 2 : 10;  // 2 seconds in test mode, 10 seconds normal
    
    if (testMode) {
        std::cout << "🧪 TEST MODE ENABLED - Using 2 second capture duration" << std::endl;
    }
    
    // Get output directory from environment, fallback to default
    const char* envOutputDir = std::getenv("FRAMES_OUTPUT_DIR");
    std::string outputDir = envOutputDir ? envOutputDir : "frames/";

    std::cout << "Using frames output directory: " << outputDir << std::endl;

    // Register signal handlers for graceful shutdown
    signal(SIGINT, signalHandler);
    signal(SIGTERM, signalHandler);

    try {
        // Step 1: Person Detection (no window)
        std::cout << std::endl << "=== STEP 1: PERSON DETECTION ===" << std::endl;
        bool personDetected = runPersonDetection();
        
        if (!personDetected) {
            std::cerr << "❌ No person detected. Aborting capture session." << std::endl;
            std::cerr << "Please ensure you are visible to the camera and try again." << std::endl;
            return 1;
        }

        std::cout << "✅ Person detected! Initializing camera for frame capture..." << std::endl;
        
        // Step 2: Camera Initialization (after person detection)
        std::cout << std::endl << "=== STEP 2: CAMERA INITIALIZATION ===" << std::endl;
        
        g_frameCapture = new FrameCapture(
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

        // Step 3: Frame Capture (window opens here)
        std::cout << std::endl << "=== STEP 3: FRAME CAPTURE ===" << std::endl;
        std::cout << "📸 Starting frame capture session..." << std::endl;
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
            
            // Run clothing segmentation analysis
            std::cout << std::endl << "=== STEP 4: CLOTHING SEGMENTATION ===" << std::endl;
            runClothingSegmentation();
            
            // Run fashion analysis with Python
            std::cout << std::endl << "=== STEP 5: MIRA'S FASHION ANALYSIS ===" << std::endl;
            runFashionAnalysis();
            
            // Clean up
            delete g_frameCapture;
            g_frameCapture = nullptr;
            
            return 0;
        } else {
            std::cerr << "Error: No frames were captured" << std::endl;
            
            // Clean up
            delete g_frameCapture;
            g_frameCapture = nullptr;
            
            return 1;
        }

    } catch (const std::exception& e) {
        std::cerr << "Exception occurred: " << e.what() << std::endl;
        
        // Clean up
        if (g_frameCapture != nullptr) {
            delete g_frameCapture;
            g_frameCapture = nullptr;
        }
        
        return 1;
    } catch (...) {
        std::cerr << "Unknown exception occurred" << std::endl;
        
        // Clean up
        if (g_frameCapture != nullptr) {
            delete g_frameCapture;
            g_frameCapture = nullptr;
        }
        
        return 1;
    }

    return 0;
}