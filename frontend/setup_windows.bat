@echo off
echo ================================
echo Mira AI Fashion Assistant Setup
echo ================================
echo.

echo Checking Python installation...
python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo ERROR: Python is not installed or not in PATH
    echo Please install Python 3.8+ from https://python.org
    pause
    exit /b 1
)

echo Installing Python dependencies...
pip install -r requirements.txt
if %errorlevel% neq 0 (
    echo ERROR: Failed to install Python dependencies
    pause
    exit /b 1
)

echo.
echo Checking for conda...
conda --version >nul 2>&1
if %errorlevel% neq 0 (
    echo WARNING: Conda not found. Please install Miniconda for OpenCV support
    echo Download from: https://docs.conda.io/en/latest/miniconda.html
    pause
) else (
    echo Creating conda environment with OpenCV...
    conda create -n mira-opencv python=3.9 opencv=4.10.0 qt=6 -c conda-forge -y
    if %errorlevel% neq 0 (
        echo ERROR: Failed to create conda environment
        pause
        exit /b 1
    )
)

echo.
echo Checking for CMake...
cmake --version >nul 2>&1
if %errorlevel% neq 0 (
    echo ERROR: CMake is not installed
    echo Please install Visual Studio with C++ development tools
    pause
    exit /b 1
)

echo.
echo Setup completed successfully!
echo.
echo Next steps:
echo 1. Edit .env file with your OpenAI API key
echo 2. Run: conda activate mira-opencv (if using conda)
echo 3. Build the project: cd camera_module && mkdir build && cd build && cmake .. && cmake --build . --config Release
echo 4. Copy DLLs (see SETUP.md for details)
echo 5. Run: camera_module\build\bin\Release\mira_camera.exe
echo.
pause