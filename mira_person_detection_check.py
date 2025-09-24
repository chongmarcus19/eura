#!/usr/bin/env python3
"""
Mira Person Detection Check
Runs person detection without preview window - designed for C++ integration
Only displays output when a person is detected or timeout occurs
"""

import cv2
import argparse
from ultralytics import YOLO
import time

def check_person_detection(camera_index=0, confidence_threshold=0.5, max_wait_time=30):
    """
    Check for person detection without showing preview window
    Returns True if person detected, False otherwise
    """
    print("🌟 Mira Person Detection Check")
    print("=" * 40)
    
    # Load YOLO model
    try:
        model = YOLO('yolov8n.pt')
        print("✅ YOLOv8 model loaded successfully")
    except Exception as e:
        print(f"❌ Failed to load YOLO model: {e}")
        return False
    
    # Initialize camera
    cap = cv2.VideoCapture(camera_index, cv2.CAP_DSHOW)
    if not cap.isOpened():
        print("❌ Failed to open camera")
        return False
    
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
    cap.set(cv2.CAP_PROP_FPS, 30)
    
    print(f"🎯 Looking for person with confidence >= {confidence_threshold}")
    print(f"⏱️  Maximum wait time: {max_wait_time} seconds")
    print("🔍 Running background detection (no preview window)...")
    
    start_time = time.time()
    
    try:
        while time.time() - start_time < max_wait_time:
            ret, frame = cap.read()
            if not ret:
                continue
            
            # Run person detection
            results = model(frame, verbose=False)
            
            # Check for person detection
            for result in results:
                boxes = result.boxes
                if boxes is not None:
                    for box in boxes:
                        class_id = int(box.cls[0])
                        confidence = float(box.conf[0])
                        
                        # Class 0 is 'person' in COCO dataset
                        if class_id == 0 and confidence >= confidence_threshold:
                            x1, y1, x2, y2 = map(int, box.xyxy[0])
                            print(f"✅ Person detected!")
                            print(f"📍 Bounding box: ({x1}, {y1}, {x2}, {y2})")
                            print(f"🎯 Confidence: {confidence:.3f}")
                            print("🎉 Person detection successful - ready for frame capture!")
                            cap.release()
                            return True
            
            # Small delay to prevent excessive CPU usage
            time.sleep(0.1)
    
    except KeyboardInterrupt:
        print("\n⚠️ Detection interrupted by user")
    except Exception as e:
        print(f"❌ Error during detection: {e}")
    finally:
        cap.release()
    
    print("😞 No person detected within time limit")
    return False

def main():
    parser = argparse.ArgumentParser(description="Mira Person Detection Check")
    parser.add_argument("--camera", type=int, default=0, help="Camera index (default: 0)")
    parser.add_argument("--confidence", type=float, default=0.5, help="Confidence threshold (default: 0.5)")
    parser.add_argument("--max-wait", type=int, default=30, help="Maximum wait time in seconds (default: 30)")
    
    args = parser.parse_args()
    
    # Run person detection
    person_detected = check_person_detection(
        camera_index=args.camera,
        confidence_threshold=args.confidence,
        max_wait_time=args.max_wait
    )
    
    if person_detected:
        exit(0)  # Success
    else:
        exit(1)  # No person detected

if __name__ == "__main__":
    main()