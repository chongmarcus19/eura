# Mira AI Fashion Assistant

An AI-powered fashion assistant that captures photos of your outfit and provides personalized styling feedback using computer vision and OpenAI's GPT-4 Vision API.

## Features

- 📸 **Smart Camera Capture**: Automatic photo capture with live preview
- 🎨 **AI Fashion Analysis**: Personalized styling advice from Mira, your AI fashion consultant  
- 🔄 **Real-time Processing**: Instant feedback on your outfit choices
- 🎯 **Cross-platform**: Works on Windows, macOS, and Linux
- 🚀 **Easy Setup**: Simple installation with detailed setup guide

## Quick Start

1. **Clone the repository**
   ```bash
   git clone https://github.com/WahabAkanbi/Mira.git
   cd Mira
   ```

2. **Set up your environment**
   - Copy `.env.example` to `.env`
   - Add your OpenAI API key to `.env`
   - Follow the detailed setup guide in `SETUP.md`

3. **Build and run**
   ```bash
   # See SETUP.md for full build instructions
   cd camera_module/build
   ./mira_camera  # or mira_camera.exe on Windows
   ```

## How It Works

1. **Capture**: Mira captures photos using your camera
2. **Process**: Images are processed and converted for optimal quality
3. **Analyze**: OpenAI's GPT-4 Vision API analyzes your outfit
4. **Feedback**: Receive personalized fashion advice and styling tips

## Requirements

- **Python 3.8+** with NumPy, Pillow, and requests
- **OpenCV 4.x** for computer vision
- **CMake** and C++ compiler for building
- **OpenAI API Key** for fashion analysis
- **Camera** (webcam or built-in)

## Documentation

- 📋 **[Setup Guide](SETUP.md)** - Detailed installation instructions
- 🔧 **[Requirements](requirements.txt)** - Python dependencies
- 🖥️ **[Windows Setup](setup_windows.bat)** - Automated Windows installation

## System Architecture

- **C++ Core**: High-performance camera capture and frame processing
- **Python Scripts**: Image conversion and AI analysis integration
- **OpenAI Integration**: GPT-4 Vision API for fashion expertise
- **Cross-platform**: CMake build system for portability

## Contributing

Contributions are welcome! Please feel free to submit issues and pull requests.

## License

See [LICENSE](LICENSE) file for details.

---

*Mira - Your personal AI fashion consultant* ✨
