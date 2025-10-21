#!/usr/bin/env python3
"""
Mira EC2 Segmentation API Server
Flask server that receives images and returns segmented results using Detectron2 + SegFormer pipeline
"""

import os
import io
import cv2
import numpy as np
from flask import Flask, request, jsonify, send_file
from werkzeug.utils import secure_filename
from pathlib import Path
import tempfile
import logging
import sys
import traceback
from datetime import datetime
import subprocess
import zipfile
import secrets
from functools import wraps

# Add the current directory to Python path for imports
sys.path.insert(0, '/home/ubuntu')

# Import FashionCLIP analysis
from fashionclip_analysis import analyze_clothing_item

# Generate or set API key
API_KEY = os.environ.get('MIRA_API_KEY', 'mira-seg-2025-' + secrets.token_urlsafe(16))
print(f"🔐 API Key: {API_KEY}")

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Flask app configuration
app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024  # 16MB max file size

# Allowed image extensions
ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'bmp', 'tiff'}

def require_api_key(f):
    """Decorator to require API key authentication"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        # Check for API key in headers
        api_key = request.headers.get('X-API-Key') or request.form.get('api_key')
        
        if not api_key:
            logger.warning("API request without API key")
            return jsonify({'error': 'API key required. Provide X-API-Key header or api_key form field.'}), 401
        
        if api_key != API_KEY:
            logger.warning(f"Invalid API key attempted: {api_key[:10]}...")
            return jsonify({'error': 'Invalid API key'}), 403
        
        return f(*args, **kwargs)
    return decorated_function

def analyze_fashion_items(cutouts_dir, results_dir):
    """
    Analyze fashion items using FashionCLIP for upper clothes and pants only
    
    Args:
        cutouts_dir: Directory containing individual clothing cutouts
        results_dir: Directory to store analysis results
        
    Returns:
        dict: Fashion analysis results
    """
    logger.info("Starting FashionCLIP analysis for key clothing items...")
    
    # Target only the main clothing items
    target_items = {
        'upper_clothes': 'clothing_item_04_upper_clothes.jpg',
        'pants': 'clothing_item_06_pants.jpg'
    }
    
    fashion_results = {}
    embeddings_dir = Path(results_dir) / 'fashion_embeddings'
    embeddings_dir.mkdir(exist_ok=True)
    
    for item_type, filename in target_items.items():
        item_path = Path(cutouts_dir) / filename
        
        if item_path.exists():
            logger.info(f"Analyzing {item_type}: {filename}")
            
            try:
                # Analyze the clothing item
                analysis = analyze_clothing_item(str(item_path), save_embedding=False)
                
                if analysis['success']:
                    # Save embedding with descriptive name
                    embedding_filename = f"{item_type}_embedding.npy"
                    embedding_path = embeddings_dir / embedding_filename
                    
                    import numpy as np
                    np.save(embedding_path, np.array(analysis['embedding']))
                    
                    # Store results
                    fashion_results[item_type] = {
                        'predicted_category': analysis['predicted_category'],
                        'confidence': analysis['confidence'],
                        'top_categories': analysis['top_categories'][:3],  # Top 3 only
                        'embedding_path': str(embedding_path),
                        'source_image': str(item_path)
                    }
                    
                    logger.info(f"✅ {item_type}: {analysis['predicted_category']} (confidence: {analysis['confidence']:.3f})")
                else:
                    logger.error(f"❌ Failed to analyze {item_type}: {analysis['error']}")
                    fashion_results[item_type] = {
                        'error': analysis['error'],
                        'source_image': str(item_path)
                    }
                    
            except Exception as e:
                logger.error(f"❌ Error analyzing {item_type}: {e}")
                fashion_results[item_type] = {
                    'error': str(e),
                    'source_image': str(item_path)
                }
        else:
            logger.warning(f"⚠️  {item_type} not found: {filename}")
            fashion_results[item_type] = {
                'error': 'Item not found in segmentation results',
                'expected_path': str(item_path)
            }
    
    logger.info(f"FashionCLIP analysis completed. Processed {len([r for r in fashion_results.values() if 'predicted_category' in r])} items successfully.")
    
    return fashion_results

def allowed_file(filename):
    """Check if uploaded file has allowed extension"""
    return '.' in filename and \
           filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

def image_to_numpy(image_data):
    """Convert image bytes to numpy array"""
    try:
        # Convert bytes to numpy array
        nparr = np.frombuffer(image_data, np.uint8)
        
        # Decode image
        image = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        
        if image is None:
            raise ValueError("Could not decode image data")
        
        return image
    except Exception as e:
        logger.error(f"Error converting image to numpy: {e}")
        raise

def numpy_to_jpeg_bytes(image_array):
    """Convert numpy array to JPEG bytes"""
    try:
        # Encode image as JPEG
        encode_param = [int(cv2.IMWRITE_JPEG_QUALITY), 95]
        success, encoded_image = cv2.imencode('.jpg', image_array, encode_param)
        
        if not success:
            raise ValueError("Could not encode image as JPEG")
        
        return encoded_image.tobytes()
    except Exception as e:
        logger.error(f"Error converting numpy to JPEG bytes: {e}")
        raise

def run_segmentation_pipeline(input_image_path, temp_dir, confidence=0.5):
    """
    Run the complete segmentation pipeline using add_to_closet.py
    
    Args:
        input_image_path: Path to input image
        temp_dir: Temporary directory for processing
        confidence: Detection confidence threshold
        
    Returns:
        dict: Results containing segmented image paths and metadata
    """
    try:
        logger.info(f"Starting segmentation pipeline for: {input_image_path}")
        
        # Change to the ubuntu directory for pipeline execution
        original_cwd = os.getcwd()
        os.chdir('/home/ubuntu')
        
        try:
            # Run the complete pipeline using add_to_closet.py
            pipeline_cmd = [
                '/bin/bash', '-c',
                f'source /home/ubuntu/mira_env/bin/activate && python segmentation/add_to_closet.py --input "{input_image_path}" --confidence {confidence}'
            ]
            
            logger.info("Running complete segmentation pipeline...")
            result = subprocess.run(pipeline_cmd, capture_output=True, text=True, timeout=180)
            
            if result.returncode != 0:
                logger.error(f"Pipeline failed: {result.stderr}")
                raise Exception(f"Pipeline failed: {result.stderr}")
            
            # Extract results from pipeline output
            input_stem = Path(input_image_path).stem
            person_cutout = f"/home/ubuntu/demo_segmentation_results/{input_stem}_person_00_conf1.00.jpg"
            
            # Verify person cutout was created
            if not Path(person_cutout).exists():
                logger.error(f"Person cutout not found: {person_cutout}")
                raise Exception("No person detected in image")
            
            # Collect results - now using my_closet unified structure
            results = {
                'person_cutout': person_cutout,
                'segmentation_results': '/home/ubuntu/my_closet',
                'overlay_image': f'/home/ubuntu/clothing_segmentation_results/{input_stem}_clothing_overlay.jpg',
                'comparison_image': f'/home/ubuntu/clothing_segmentation_results/{input_stem}_clothing_comparison.jpg',
                'colored_segmentation': f'/home/ubuntu/clothing_segmentation_results/{input_stem}_clothing_colored_segmentation.jpg'
            }
            
            # Run FashionCLIP analysis on key clothing items from my_closet
            try:
                logger.info("Running FashionCLIP analysis on key clothing items...")
                cutouts_dir = f'/home/ubuntu/my_closet/items'
                fashion_analysis = analyze_fashion_items(cutouts_dir, '/home/ubuntu/my_closet')
                results['fashion_analysis'] = fashion_analysis
                
                # Log the highest confidence predictions
                for item_type, analysis in fashion_analysis.items():
                    if 'predicted_category' in analysis:
                        logger.info(f"🏷️  {item_type.title()}: {analysis['predicted_category']} (confidence: {analysis['confidence']:.3f})")
                        
            except Exception as e:
                logger.error(f"FashionCLIP analysis failed: {e}")
                results['fashion_analysis'] = {'error': str(e)}
            
            logger.info("Segmentation pipeline completed successfully")
            return results
            
        finally:
            # Restore original working directory
            os.chdir(original_cwd)
            
    except subprocess.TimeoutExpired:
        logger.error("Pipeline execution timed out")
        raise Exception("Pipeline execution timed out")
    except Exception as e:
        logger.error(f"Pipeline execution failed: {e}")
        raise

@app.route('/health', methods=['GET'])
def health_check():
    """Health check endpoint"""
    return jsonify({
        'status': 'healthy',
        'timestamp': datetime.now().isoformat(),
        'service': 'mira-segmentation-api'
    })

@app.route('/segment', methods=['POST'])
@require_api_key
def segment_image():
    """
    Main segmentation endpoint
    Receives image file and returns segmented result
    """
    try:
        logger.info("Received segmentation request")
        
        # Check if image file is present
        if 'image' not in request.files:
            logger.warning("No image file in request")
            return jsonify({'error': 'No image file provided'}), 400
        
        file = request.files['image']
        
        # Check if file is selected
        if file.filename == '':
            logger.warning("No file selected")
            return jsonify({'error': 'No file selected'}), 400
        
        # Check file extension
        if not allowed_file(file.filename):
            logger.warning(f"Invalid file type: {file.filename}")
            return jsonify({'error': 'Invalid file type. Allowed: png, jpg, jpeg, bmp, tiff'}), 400
        
        # Get optional parameters
        confidence = request.form.get('confidence', '0.5')
        output_format = request.form.get('format', 'image')  # 'image' or 'json'
        
        logger.info(f"Processing file: {file.filename}, confidence: {confidence}, format: {output_format}")
        
        # Read image data
        image_data = file.read()
        logger.info(f"Received {len(image_data)} bytes of image data")
        
        # Convert to numpy array to validate
        try:
            image_array = image_to_numpy(image_data)
            logger.info(f"Image shape: {image_array.shape}")
        except Exception as e:
            logger.error(f"Invalid image data: {e}")
            return jsonify({'error': f'Invalid image data: {str(e)}'}), 400
        
        # Create temporary directory for processing
        with tempfile.TemporaryDirectory() as temp_dir:
            # Save input image to temporary file
            input_filename = secure_filename(file.filename)
            input_path = os.path.join(temp_dir, input_filename)
            
            # Write image data to file
            with open(input_path, 'wb') as f:
                f.write(image_data)
            
            logger.info(f"Saved input image to: {input_path}")
            
            # Run segmentation pipeline
            try:
                results = run_segmentation_pipeline(input_path, temp_dir, float(confidence))
            except Exception as e:
                logger.error(f"Segmentation pipeline failed: {e}")
                return jsonify({'error': f'Segmentation failed: {str(e)}'}), 500
            
            # Return results based on requested format
            if output_format == 'json':
                # Return JSON with metadata and base64 encoded images
                response_data = {
                    'success': True,
                    'timestamp': datetime.now().isoformat(),
                    'input_filename': file.filename,
                    'results': results
                }
                
                # Add base64 encoded images if they exist
                if Path(results['overlay_image']).exists():
                    with open(results['overlay_image'], 'rb') as img_file:
                        import base64
                        response_data['overlay_image_base64'] = base64.b64encode(img_file.read()).decode()
                
                # Add fashion analysis summary to response
                if 'fashion_analysis' in results and not 'error' in results['fashion_analysis']:
                    fashion_summary = {}
                    for item_type, analysis in results['fashion_analysis'].items():
                        if 'predicted_category' in analysis:
                            fashion_summary[item_type] = {
                                'category': analysis['predicted_category'],
                                'confidence': analysis['confidence'],
                                'top_predictions': analysis['top_categories']
                            }
                    response_data['fashion_analysis'] = fashion_summary
                
                return jsonify(response_data)
            
            else:
                # Return zip file containing only the individual clothing cutouts from my_closet
                cutouts_dir = os.path.join(results.get('segmentation_results', ''), 'items')
                
                if not os.path.exists(cutouts_dir):
                    logger.error(f"Cutouts directory not found: {cutouts_dir}")
                    return jsonify({'error': 'No clothing cutouts generated'}), 500
                
                # Find all cutout files
                cutout_files = []
                for file_path in Path(cutouts_dir).glob('clothing_item_*.jpg'):
                    if file_path.is_file():
                        cutout_files.append(file_path)
                
                if not cutout_files:
                    logger.error("No clothing cutout files found")
                    return jsonify({'error': 'No clothing cutouts found'}), 500
                
                # Create zip file in memory
                zip_buffer = io.BytesIO()
                
                try:
                    with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zip_file:
                        for cutout_file in cutout_files:
                            # Add each cutout to the zip with just the filename
                            zip_file.write(cutout_file, cutout_file.name)
                    
                    zip_buffer.seek(0)
                    
                    logger.info(f"Created zip file with {len(cutout_files)} clothing cutouts")
                    
                    # Return zip file
                    return send_file(
                        zip_buffer,
                        mimetype='application/zip',
                        as_attachment=True,
                        download_name=f"clothing_cutouts_{file.filename.split('.')[0]}.zip"
                    )
                    
                except Exception as e:
                    logger.error(f"Error creating zip file: {e}")
                    return jsonify({'error': f'Error creating cutouts archive: {str(e)}'}), 500
    
    except Exception as e:
        logger.error(f"Unexpected error in segment_image: {e}")
        logger.error(traceback.format_exc())
        return jsonify({'error': f'Internal server error: {str(e)}'}), 500

@app.route('/', methods=['GET'])
def index():
    """Root endpoint with API information"""
    return jsonify({
        'service': 'Mira EC2 Segmentation API',
        'version': '1.0.0',
        'endpoints': {
            'POST /segment': 'Main segmentation endpoint - send image file',
            'GET /health': 'Health check endpoint',
            'GET /': 'This information endpoint'
        },
        'usage': {
            'curl_example': 'curl -X POST -H "X-API-Key: YOUR_API_KEY" -F "image=@your_image.jpg" http://your-ec2-ip:5000/segment -o clothing_cutouts.zip',
            'parameters': {
                'image': 'Image file (required) - png, jpg, jpeg, bmp, tiff',
                'confidence': 'Detection confidence threshold (optional, default: 0.5)',
                'format': 'Response format (optional) - "image" (returns zip with cutouts) or "json"',
                'api_key': 'API key (required) - provide via X-API-Key header or api_key form field'
            }
        },
        'timestamp': datetime.now().isoformat()
    })

@app.errorhandler(413)
def file_too_large(e):
    """Handle file too large errors"""
    return jsonify({'error': 'File too large. Maximum size is 16MB'}), 413

@app.errorhandler(500)
def internal_error(e):
    """Handle internal server errors"""
    logger.error(f"Internal server error: {e}")
    return jsonify({'error': 'Internal server error'}), 500

if __name__ == '__main__':
    # Check if virtual environment is activated
    if 'mira_env' not in sys.executable:
        print("⚠️  Warning: Virtual environment may not be activated")
        print("Please run: source /home/ubuntu/mira_env/bin/activate")
    
    # Check if required files exist
    required_files = [
        '/home/ubuntu/segmentation/person_segmentation.py',
        '/home/ubuntu/segmentation/clothing_segmentation.py',
        '/home/ubuntu/segmentation/add_to_closet.py'
    ]
    
    for file_path in required_files:
        if not Path(file_path).exists():
            print(f"❌ Required file not found: {file_path}")
            sys.exit(1)
    
    print("🚀 Starting Mira EC2 Segmentation API Server")
    print("=" * 50)
    print(f"📁 Working directory: {os.getcwd()}")
    print(f"🐍 Python executable: {sys.executable}")
    print(f"🌐 Server will run on: http://0.0.0.0:5000")
    print(f"📡 Endpoint: POST /segment")
    print(f"💚 Health check: GET /health")
    print()
    
    # Run Flask server
    app.run(
        host='0.0.0.0',  # Listen on all interfaces
        port=5000,
        debug=False,     # Set to True for development
        threaded=True    # Enable threading for concurrent requests
    )