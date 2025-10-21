import sys
import numpy as np
from PIL import Image

if len(sys.argv) != 5:
    print("Usage: python convert_frame.py <width> <height> <format> <output_file>", file=sys.stderr)
    sys.exit(1)

width = int(sys.argv[1])
height = int(sys.argv[2])
format_type = sys.argv[3].lower()
output_file = sys.argv[4]

try:
    raw_data = sys.stdin.buffer.read()
    frame_array = np.frombuffer(raw_data, dtype=np.uint8)
    frame = frame_array.reshape((height, width, 3))
    frame_rgb = frame[:, :, ::-1]
    image = Image.fromarray(frame_rgb)
    
    if format_type == 'jpeg' or format_type == 'jpg':
        image.save(output_file, 'JPEG', quality=95, optimize=True)
    else:
        print(f"Unsupported format: {format_type}", file=sys.stderr)
        sys.exit(1)
        
except Exception as e:
    print(f"Error converting frame: {e}", file=sys.stderr)
    sys.exit(1)
