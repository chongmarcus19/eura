#!/usr/bin/env python3
"""
Mira Clothing Analysis Pipeline Integration
Automatically processes captured frames for clothing segmentation and analysis
Integrates with existing frame capture workflow
"""

import os
import sys
import json
import glob
from pathlib import Path
from typing import Dict, List, Optional
import argparse

# Import our modules
try:
    from mira_clothing_segmentation import ClothingSegmentation
except ImportError:
    print("Error: Could not import clothing segmentation module")
    sys.exit(1)

class MiraClothingPipeline:
    """
    Integrated pipeline for clothing analysis in Mira system
    Processes captured frames and creates clothing cutouts automatically
    """
    
    def __init__(self, frames_dir: str = "frames", output_dir: str = "clothing_analysis"):
        """
        Initialize the clothing analysis pipeline
        
        Args:
            frames_dir: Directory containing captured frames
            output_dir: Directory for clothing analysis output
        """
        self.frames_dir = Path(frames_dir)
        self.output_dir = Path(output_dir)
        self.segmenter = None
        
        # Clean and create output directories
        self._cleanup_old_data()
        (self.output_dir / "cutouts").mkdir(parents=True, exist_ok=True)
        (self.output_dir / "visualizations").mkdir(parents=True, exist_ok=True)
        (self.output_dir / "metadata").mkdir(parents=True, exist_ok=True)
        
        print(f"🏗️  Mira Clothing Analysis Pipeline")
        print(f"   Frames directory: {self.frames_dir}")
        print(f"   Output directory: {self.output_dir}")
    
    def _cleanup_old_data(self):
        """Clean up old clothing cutouts to prevent accumulation"""
        import shutil
        
        # Only clean the cutouts directory at the beginning of a new session
        cutouts_dir = self.output_dir / "cutouts"
        if cutouts_dir.exists():
            print("🗑️  Cleaning up old clothing cutouts...")
            try:
                # Remove all files in cutouts directory but keep the directory
                for file_path in cutouts_dir.iterdir():
                    if file_path.is_file():
                        file_path.unlink()
                print("   ✅ Old cutouts cleaned")
            except Exception as e:
                print(f"   ⚠️  Warning: Could not clean old cutouts: {e}")
        
        # Also clean the old clothing_cutouts directory structure if it exists
        old_cutouts_dir = self.output_dir / "clothing_cutouts"
        if old_cutouts_dir.exists():
            print("🗑️  Cleaning up old session-based cutouts...")
            try:
                shutil.rmtree(old_cutouts_dir)
                print("   ✅ Old session cutouts cleaned")
            except Exception as e:
                print(f"   ⚠️  Warning: Could not clean old session cutouts: {e}")
    
    def initialize_segmentation(self, sam_model: str = "vit_b"):
        """Initialize the clothing segmentation system"""
        print("🔧 Initializing clothing segmentation...")
        self.segmenter = ClothingSegmentation(sam_model_type=sam_model)
        print("✅ Segmentation system ready")
    
    def get_latest_session_frames(self) -> List[Path]:
        """
        Find frames from the most recent capture session
        
        Returns:
            List of frame file paths from latest session
        """
        if not self.frames_dir.exists():
            print(f"❌ Frames directory not found: {self.frames_dir}")
            return []
        
        # Find all session frame files
        frame_pattern = "session_*_frame_*.jpg"
        frame_files = list(self.frames_dir.glob(frame_pattern))
        
        if not frame_files:
            print(f"❌ No session frames found in {self.frames_dir}")
            return []
        
        # Group by session ID
        sessions = {}
        for frame_file in frame_files:
            # Extract session ID from filename
            # Format: session_YYYYMMDD_HHMMSS_mmm_frame_NNNN_front_timestamp.jpg
            parts = frame_file.stem.split('_')
            if len(parts) >= 4:
                session_id = f"session_{parts[1]}_{parts[2]}_{parts[3]}"
                if session_id not in sessions:
                    sessions[session_id] = []
                sessions[session_id].append(frame_file)
        
        if not sessions:
            print("❌ Could not parse session information from frames")
            return []
        
        # Get the latest session (most recent timestamp)
        latest_session = max(sessions.keys())
        latest_frames = sessions[latest_session]
        
        # Sort frames by frame number
        latest_frames.sort(key=lambda f: self._extract_frame_number(f))
        
        print(f"📸 Found latest session: {latest_session}")
        print(f"   Frames: {len(latest_frames)}")
        
        return latest_frames
    
    def _extract_frame_number(self, frame_path: Path) -> int:
        """Extract frame number from filename"""
        parts = frame_path.stem.split('_')
        for i, part in enumerate(parts):
            if part == 'frame' and i + 1 < len(parts):
                try:
                    return int(parts[i + 1])
                except ValueError:
                    pass
        return 0
    
    def process_session_frames(self, frames: List[Path], use_transparency: bool = True) -> Dict:
        """
        Process all frames from a capture session
        
        Args:
            frames: List of frame file paths
            use_transparency: Whether to use PNG with transparency
            
        Returns:
            Dictionary with processing results
        """
        if not frames:
            print("❌ No frames to process")
            return {}
        
        if not self.segmenter:
            print("❌ Segmentation system not initialized")
            return {}
        
        # Extract session ID from first frame
        first_frame = frames[0]
        session_id = self._extract_session_id(first_frame)
        
        print(f"\n🎯 Processing session: {session_id}")
        print(f"📸 Frames to process: {len(frames)}")
        
        session_results = {
            'session_id': session_id,
            'total_frames': len(frames),
            'processed_frames': 0,
            'total_clothing_items': 0,
            'frame_results': [],
            'clothing_summary': {},
            'best_frame': None,
            'best_frame_score': 0
        }
        
        # Process each frame
        for i, frame_path in enumerate(frames, 1):
            print(f"\n[{i}/{len(frames)}] Processing: {frame_path.name}")
            
            try:
                # Process frame for clothing segmentation
                result = self.segmenter.process_frame(
                    str(frame_path),
                    str(self.output_dir),
                    use_transparency=use_transparency,
                    create_visualization=(i == 1)  # Create visualization for first frame only
                )
                
                session_results['frame_results'].append(result)
                session_results['processed_frames'] += 1
                session_results['total_clothing_items'] += result['num_clothing_items']
                
                # Track best frame (most clothing items detected)
                if result['num_clothing_items'] > session_results['best_frame_score']:
                    session_results['best_frame'] = str(frame_path)
                    session_results['best_frame_score'] = result['num_clothing_items']
                
                print(f"   ✅ Found {result['num_clothing_items']} clothing items")
                
            except Exception as e:
                print(f"   ❌ Error processing frame: {e}")
        
        # Analyze clothing types across all frames
        session_results['clothing_summary'] = self._analyze_clothing_summary(session_results['frame_results'])
        
        # Save session summary
        summary_path = self.output_dir / "metadata" / f"{session_id}_session_summary.json"
        with open(summary_path, 'w') as f:
            json.dump(session_results, f, indent=2)
        
        print(f"\n📊 Session Analysis Complete:")
        print(f"   Frames processed: {session_results['processed_frames']}/{session_results['total_frames']}")
        print(f"   Total clothing items: {session_results['total_clothing_items']}")
        print(f"   Best frame: {Path(session_results['best_frame']).name if session_results['best_frame'] else 'None'}")
        print(f"   Session summary: {summary_path}")
        
        return session_results
    
    def _extract_session_id(self, frame_path: Path) -> str:
        """Extract session ID from frame filename"""
        parts = frame_path.stem.split('_')
        if len(parts) >= 4 and parts[0] == 'session':
            return f"session_{parts[1]}_{parts[2]}_{parts[3]}"
        return f"session_{frame_path.stem}"
    
    def _analyze_clothing_summary(self, frame_results: List[Dict]) -> Dict:
        """
        Analyze clothing items across all frames to create summary
        
        Args:
            frame_results: List of frame processing results
            
        Returns:
            Dictionary with clothing analysis summary
        """
        clothing_types = {}
        total_items = 0
        
        for result in frame_results:
            for item in result['clothing_items']:
                clothing_type = item['type']
                if clothing_type not in clothing_types:
                    clothing_types[clothing_type] = {
                        'count': 0,
                        'avg_confidence': 0,
                        'total_confidence': 0,
                        'frames_detected': 0
                    }
                
                clothing_types[clothing_type]['count'] += 1
                clothing_types[clothing_type]['total_confidence'] += item['confidence']
                clothing_types[clothing_type]['frames_detected'] += 1
                total_items += 1
        
        # Calculate averages
        for clothing_type, data in clothing_types.items():
            if data['count'] > 0:
                data['avg_confidence'] = data['total_confidence'] / data['count']
        
        return {
            'clothing_types': clothing_types,
            'total_items_detected': total_items,
            'unique_types': len(clothing_types),
            'most_common_type': max(clothing_types.keys(), key=lambda k: clothing_types[k]['count']) if clothing_types else None
        }
    
    def create_outfit_composite(self, session_results: Dict) -> Optional[str]:
        """
        Create a composite image showing all detected clothing items
        This could be enhanced to create a virtual wardrobe view
        
        Args:
            session_results: Results from session processing
            
        Returns:
            Path to composite image if created
        """
        # This is a placeholder for future enhancement
        # Could create a grid view of all clothing cutouts
        # Or a virtual outfit reconstruction
        print("💡 Outfit composite creation - feature coming soon!")
        return None
    
    def run_automatic_pipeline(self, sam_model: str = "vit_b", use_transparency: bool = True, max_frames: Optional[int] = None) -> Optional[Dict]:
        """
        Run the complete automatic pipeline on latest captured frames
        
        Args:
            sam_model: SAM model type to use
            use_transparency: Whether to use PNG with transparency
            
        Returns:
            Processing results or None if failed
        """
        print("🚀 Starting Mira Automatic Clothing Analysis Pipeline")
        print("=" * 60)
        
        try:
            # Initialize segmentation system
            self.initialize_segmentation(sam_model)
            
            # Find latest session frames
            frames = self.get_latest_session_frames()
            if not frames:
                print("❌ No frames found to process")
                return None
            
            # Limit frames for testing if specified
            if max_frames:
                frames = frames[:max_frames]
                print(f"🧪 TEST MODE: Processing only {len(frames)} frame(s)")
            
            # Process the frames
            results = self.process_session_frames(frames, use_transparency)
            
            # Create composite (future feature)
            # composite_path = self.create_outfit_composite(results)
            
            print("\n🎉 Automatic pipeline completed successfully!")
            print(f"📁 Results saved to: {self.output_dir}")
            
            return results
            
        except Exception as e:
            print(f"❌ Pipeline error: {e}")
            import traceback
            traceback.print_exc()
            return None

def main():
    """Command line interface for the clothing analysis pipeline"""
    parser = argparse.ArgumentParser(description="Mira Clothing Analysis Pipeline")
    parser.add_argument("--frames-dir", default="frames", help="Directory containing captured frames")
    parser.add_argument("--output-dir", default="clothing_analysis", help="Output directory for analysis results")
    parser.add_argument("--sam-model", default="vit_b", choices=['vit_b', 'vit_l', 'vit_h'], help="SAM model type")
    parser.add_argument("--no-transparency", action="store_true", help="Use JPG with white background instead of PNG")
    parser.add_argument("--process-session", help="Process specific session ID")
    parser.add_argument("--max-frames", type=int, default=None, help="Maximum number of frames to process (for testing)")
    
    args = parser.parse_args()
    
    # Initialize pipeline
    pipeline = MiraClothingPipeline(
        frames_dir=args.frames_dir,
        output_dir=args.output_dir
    )
    
    use_transparency = not args.no_transparency
    
    if args.process_session:
        # Process specific session
        print(f"🎯 Processing specific session: {args.process_session}")
        # Implementation for specific session processing
        print("⚠️  Specific session processing not yet implemented")
        return 1
    else:
        # Run automatic pipeline on latest session
        results = pipeline.run_automatic_pipeline(
            sam_model=args.sam_model,
            use_transparency=use_transparency,
            max_frames=args.max_frames
        )
        
        if results:
            print(f"\n✅ Pipeline completed successfully!")
            print(f"📊 Summary:")
            print(f"   Session: {results['session_id']}")
            print(f"   Frames processed: {results['processed_frames']}")
            print(f"   Clothing items found: {results['total_clothing_items']}")
            print(f"   Unique clothing types: {results['clothing_summary']['unique_types']}")
            return 0
        else:
            print("❌ Pipeline failed")
            return 1

if __name__ == "__main__":
    sys.exit(main())