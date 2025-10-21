#ifndef FRAME_CAPTURE_H
#define FRAME_CAPTURE_H

#include <opencv2/opencv.hpp>
#include <string>
#include <chrono>
#include <memory>
#include <thread>
#include <queue>
#include <mutex>
#include <atomic>

/**
 * FrameCapture class for Mira AI Fashion Assistant
 * Handles camera initialization, frame capture, and file operations
 * Designed for Raspberry Pi with OpenCV
 */
class FrameCapture {
public:
    /**
     * Constructor
     * @param cameraIndex Camera device index (default: 0)
     * @param frameWidth Target frame width (default: 640)
     * @param frameHeight Target frame height (default: 480)
     * @param targetFPS Target frames per second (default: 2.5)
     */
    FrameCapture(int cameraIndex = 0, 
                 int frameWidth = 640, 
                 int frameHeight = 480, 
                 double targetFPS = 2.5);
    
    /**
     * Destructor - ensures proper cleanup
     */
    ~FrameCapture();

    /**
     * Initialize camera and verify it's working
     * @return true if initialization successful, false otherwise
     */
    bool initialize();

    /**
     * Start capturing frames for a specified duration
     * @param durationSeconds Duration to capture frames (default: 10 seconds)
     * @param outputDir Directory to save frames (default: "../frames/")
     * @param sessionId Unique session identifier
     * @param showPreview Show live video preview window (default: true)
     * @return Number of frames successfully captured
     */
    int captureSession(int durationSeconds = 10, 
                      const std::string& outputDir = "../frames/",
                      const std::string& sessionId = "",
                      bool showPreview = true);

    /**
     * Capture a single frame and save it
     * @param outputDir Directory to save the frame
     * @param sessionId Session identifier
     * @param frameNumber Frame sequence number
     * @param angle Camera angle identifier
     * @return true if frame captured and saved successfully
     */
    bool captureSingleFrame(const std::string& outputDir,
                           const std::string& sessionId,
                           int frameNumber,
                           const std::string& angle = "front");

    /**
     * Check if camera is initialized and ready
     * @return true if camera is ready
     */
    bool isReady() const;

    /**
     * Get current camera resolution
     * @return pair of (width, height)
     */
    std::pair<int, int> getResolution() const;

    /**
     * Set target FPS for capture
     * @param fps Target frames per second
     */
    void setTargetFPS(double fps);

    /**
     * Get the current session ID
     * @return Current session ID string
     */
    std::string getCurrentSessionId() const;

    /**
     * Clear all files from the frames directory
     * @param outputDir Directory to clear (default: "../frames/")
     * @return true if directory was cleared successfully
     */
    bool clearFramesDirectory(const std::string& outputDir = "../frames/");

private:
    cv::VideoCapture camera_;
    int cameraIndex_;
    int frameWidth_;
    int frameHeight_;
    double targetFPS_;
    bool initialized_;
    std::string currentSessionId_;

    // Background frame saving
    struct FrameSaveTask {
        cv::Mat frame;
        std::string filepath;
        std::string filename;
        int frameNumber;
    };
    
    std::queue<FrameSaveTask> frameSaveQueue_;
    std::thread frameSaveThread_;
    std::mutex queueMutex_;
    std::atomic<bool> shouldStopSaveThread_;
    
    /**
     * Background thread function for saving frames without blocking preview
     */
    void frameSaveWorker();

    /**
     * Generate a unique session ID based on timestamp
     * @return Unique session ID string
     */
    std::string generateSessionId();

    /**
     * Generate filename with timestamp, angle, and session info
     * @param sessionId Session identifier
     * @param frameNumber Frame sequence number
     * @param angle Camera angle
     * @return Complete filename with extension
     */
    std::string generateFilename(const std::string& sessionId,
                                int frameNumber,
                                const std::string& angle);

    /**
     * Queue a frame for background saving (non-blocking)
     * @param frame OpenCV Mat containing the frame
     * @param filepath Full path where to save the frame
     * @param filename Filename for console output
     * @param frameNumber Frame number for console output
     */
    void saveFrameAsync(const cv::Mat& frame, const std::string& filepath, 
                       const std::string& filename, int frameNumber);

    /**
     * Save frame to file with atomic write (temp file + rename)
     * @param frame OpenCV Mat containing the frame
     * @param filepath Full path where to save the frame
     * @return true if save successful
     */
    bool saveFrameAtomic(const cv::Mat& frame, const std::string& filepath);

    /**
     * Create directory if it doesn't exist
     * @param path Directory path
     * @return true if directory exists or was created successfully
     */
    bool ensureDirectoryExists(const std::string& path);

    /**
     * Get current timestamp as string
     * @return Timestamp in format YYYYMMDD_HHMMSS_mmm
     */
    std::string getCurrentTimestamp();
};

#endif // FRAME_CAPTURE_H