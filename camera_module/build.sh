#!/bin/bash

# Mira Camera Module Build Script
# Automated build script for Raspberry Pi

set -e  # Exit on any error

echo "=== Mira Camera Module Build Script ==="
echo "Checking system and building camera module..."
echo

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# Function to print colored output
print_status() {
    echo -e "${GREEN}[INFO]${NC} $1"
}

print_warning() {
    echo -e "${YELLOW}[WARN]${NC} $1"
}

print_error() {
    echo -e "${RED}[ERROR]${NC} $1"
}

# Check if we're on Raspberry Pi
check_system() {
    print_status "Checking system compatibility..."
    
    if [[ $(uname -m) == arm* ]] || [[ $(uname -m) == aarch64 ]]; then
        print_status "ARM architecture detected - good for Raspberry Pi!"
        SYSTEM_TYPE="ARM"
    else
        print_warning "Non-ARM architecture detected. This script is optimized for Raspberry Pi."
        SYSTEM_TYPE="OTHER"
    fi
    
    # Check OS
    if grep -q "Raspberry Pi" /proc/device-tree/model 2>/dev/null; then
        print_status "Raspberry Pi detected!"
    elif command -v lsb_release &> /dev/null && lsb_release -si | grep -qi "raspbian\|debian"; then
        print_status "Debian-based system detected"
    else
        print_warning "Unknown system. Proceeding with standard build..."
    fi
}

# Check dependencies
check_dependencies() {
    print_status "Checking dependencies..."
    
    # Check CMake
    if ! command -v cmake &> /dev/null; then
        print_error "CMake not found. Installing..."
        sudo apt update && sudo apt install -y cmake
    else
        CMAKE_VERSION=$(cmake --version | head -n1 | cut -d' ' -f3)
        print_status "CMake found: version $CMAKE_VERSION"
    fi
    
    # Check GCC
    if ! command -v g++ &> /dev/null; then
        print_error "GCC not found. Installing build tools..."
        sudo apt update && sudo apt install -y build-essential
    else
        GCC_VERSION=$(g++ --version | head -n1 | cut -d' ' -f4)
        print_status "GCC found: version $GCC_VERSION"
    fi
    
    # Check OpenCV
    if ! pkg-config --exists opencv4; then
        print_warning "OpenCV not found. Would you like to install it? (y/n)"
        read -r response
        if [[ "$response" =~ ^[Yy]$ ]]; then
            install_opencv
        else
            print_error "OpenCV is required. Please install it manually."
            exit 1
        fi
    else
        OPENCV_VERSION=$(pkg-config --modversion opencv4)
        print_status "OpenCV found: version $OPENCV_VERSION"
    fi
}

# Install OpenCV
install_opencv() {
    print_status "Installing OpenCV and dependencies..."
    
    sudo apt update
    sudo apt install -y \
        libopencv-dev \
        libopencv-contrib-dev \
        libgtk-3-dev \
        libavcodec-dev \
        libavformat-dev \
        libswscale-dev \
        libv4l-dev \
        libxvidcore-dev \
        libx264-dev \
        libjpeg-dev \
        libpng-dev \
        libtiff-dev
    
    print_status "OpenCV installation completed!"
}

# Check camera
check_camera() {
    print_status "Checking camera availability..."
    
    if ls /dev/video* &> /dev/null; then
        print_status "Camera devices found:"
        ls /dev/video* | while read device; do
            echo "  - $device"
        done
    else
        print_warning "No camera devices found. Make sure your camera is connected."
        print_warning "You can test the build anyway and connect camera later."
    fi
}

# Build project
build_project() {
    print_status "Building Mira Camera Module..."
    
    # Create build directory
    if [ ! -d "build" ]; then
        mkdir build
        print_status "Created build directory"
    fi
    
    cd build
    
    # Configure with CMake
    print_status "Configuring build with CMake..."
    if [ "$SYSTEM_TYPE" == "ARM" ]; then
        cmake -DCMAKE_BUILD_TYPE=Release ..
    else
        cmake -DCMAKE_BUILD_TYPE=Release ..
    fi
    
    # Build
    print_status "Compiling (this may take a few minutes)..."
    make -j$(nproc)
    
    cd ..
    
    print_status "Build completed successfully!"
}

# Test build
test_build() {
    print_status "Testing camera module..."
    
    if [ -f "build/bin/mira_camera" ]; then
        print_status "Executable found: build/bin/mira_camera"
        
        # Test camera initialization
        print_status "Testing camera initialization..."
        if ./build/bin/mira_camera --test; then
            print_status "Camera test passed!"
        else
            print_warning "Camera test failed. Check camera connection."
            return 1
        fi
    else
        print_error "Executable not found after build!"
        return 1
    fi
}

# Create necessary directories
setup_directories() {
    print_status "Setting up directories..."
    
    # Ensure frames directory exists
    if [ ! -d "../frames" ]; then
        mkdir -p "../frames"
        print_status "Created frames directory"
    fi
    
    # Set permissions
    chmod 755 "../frames"
}

# Main execution
main() {
    echo "Starting build process..."
    echo
    
    check_system
    echo
    
    check_dependencies
    echo
    
    check_camera
    echo
    
    setup_directories
    echo
    
    build_project
    echo
    
    if test_build; then
        echo
        print_status "=== BUILD SUCCESSFUL ==="
        echo
        echo "Next steps:"
        echo "1. Test with: ./build/bin/mira_camera --test"
        echo "2. Capture frames: ./build/bin/mira_camera"
        echo "3. View help: ./build/bin/mira_camera --help"
        echo
        echo "Frames will be saved to: $(realpath ../frames)"
        echo
    else
        echo
        print_warning "Build completed but tests failed."
        print_warning "Check camera connection and try again."
        echo
    fi
}

# Parse command line arguments
INSTALL_DEPS=false
TEST_ONLY=false

while [[ $# -gt 0 ]]; do
    case $1 in
        --install-deps)
            INSTALL_DEPS=true
            shift
            ;;
        --test-only)
            TEST_ONLY=true
            shift
            ;;
        --help)
            echo "Mira Camera Module Build Script"
            echo
            echo "Options:"
            echo "  --install-deps  Force installation of dependencies"
            echo "  --test-only     Only run tests, don't build"
            echo "  --help          Show this help"
            echo
            exit 0
            ;;
        *)
            print_error "Unknown option: $1"
            exit 1
            ;;
    esac
done

# Run appropriate function
if [ "$TEST_ONLY" = true ]; then
    test_build
elif [ "$INSTALL_DEPS" = true ]; then
    install_opencv
    main
else
    main
fi