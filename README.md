# VideoDuplicates

**Find duplicate videos by visual content, not by file name or file size.**

VideoDuplicates is a local Windows 10/11 desktop application for cleaning up video collections. It can identify differently encoded or resized copies of the same video and tolerate some missing or extra footage at the beginning or end.

**Current version:** 0.7 – Performance Edition

![VideoDuplicates 0.6 showing a matching video pair](docs/screenshot.png)

*Screenshot of the actual Tkinter application running under Linux with illustrative sample results. The appearance on Windows may differ.*

## Features

- Content-based matching using perceptual hashes of sampled video frames.
- Comparison across different file names, containers, resolutions, bitrates and encodings.
- Offset-aware matching for videos with shorter or longer intros and outros.
- Four scan modes: Ultra Turbo, Turbo, Fast and Accurate.
- FFmpeg hardware decoding options for AMD (D3D11VA), NVIDIA (CUDA/NVDEC), automatic selection and CPU-only operation, with CPU fallback.
- Local SQLite fingerprint cache, progress reporting and cancellation.
- Duplicate pairs with resolution, file size, duration, average total bitrate, similarity and paths.
- Separate Unreadable tab for files that cannot be analyzed, including missing video streams.
- Manual file selection, opening in the default video player and confirmed removal via the Recycle Bin.
- Seven interface languages: English, Deutsch, Español, Italiano, Français, 简体中文 and 日本語. English is the default; language changes take effect immediately and are remembered.
- Offline scanning: videos and fingerprints are not uploaded.

## Getting started

### Requirements

- Windows 10 or 11.
- Python 3.11 or 3.12 recommended for running from source or building.
- Optional compatible AMD or NVIDIA GPU and current graphics driver.
- Internet access for the initial dependency installation/build, but not for scans.

### Run from source

1. Download the repository using **Code → Download ZIP**, or clone it.
2. Extract the archive and install Python from [python.org](https://www.python.org/downloads/).
3. Double-click **Start.bat**.

The script creates a local virtual environment, installs the dependencies and opens the application.

Alternatively, from a Windows command prompt in the project directory:

~~~bat
py -3 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe video_duplicates.py
~~~

### Build a standalone Windows executable

Double-click **Build_EXE.bat**. PyInstaller packages the Python application, its dependencies and the FFmpeg binary supplied by imageio-ffmpeg. The output is:

~~~text
dist\VideoDuplicates.exe
~~~

The resulting executable is intended to run without a separate Python installation. No precompiled or signed Windows binary is included in this repository. The Windows build and actual GPU decoding paths have not yet been verified on physical Windows hardware.

## How to use

1. Choose a folder and optionally include its subfolders.
2. Set the minimum similarity (80% is a reasonable starting point).
3. Choose a scan mode and decoding option.
4. Start the scan and review the matching pairs.
5. Double-click files to inspect them, or select files with Ctrl/Shift and move unwanted copies to the Recycle Bin.
6. Review the Unreadable tab separately. Do not assume all listed files are corrupt.

The application requires confirmation before moving files and checks whether their size or modification time changed since the scan. It blocks selecting both members of a reported pair in the same deletion operation. There is no automatic deletion. Review all matches yourself and keep backups of important files; Recycle Bin support depends on the drive and operating system.

### Scan modes

| Mode | Sample interval | Use case |
| --- | ---: | --- |
| Ultra Turbo (default) | Up to 96 sparse seeks, then 6-second verification | Approximate candidate search |
| Turbo | 6 seconds | Initial scan of a large collection |
| Fast | 3 seconds | Balance of sampling density and speed |
| Accurate | 1 second | More detailed comparison |

The default FFmpeg path reads video sequentially. The alternative seek mode uses OpenCV to jump to sample timestamps and does not use GPU acceleration. Actual speed depends on storage, codecs, duration and hardware. Sequential decoding still processes intervening frames; a longer sample interval does not necessarily reduce decoding time proportionally.

### Hardware acceleration

| Setting | Decoder |
| --- | --- |
| Automatic | FFmpeg automatic hardware acceleration |
| AMD (D3D11VA) | Direct3D 11 hardware decoding, targeting an AMD adapter |
| NVIDIA (CUDA) | CUDA/NVDEC hardware decoding |
| CPU only | Software decoding |

If a GPU attempt fails, the program retries with the CPU. The status shows the decoder attempt, not confirmation of successful hardware acceleration. Scaling and hashing remain CPU-based.

## Cache and privacy

Version 0.7 stores its data in:

~~~text
%LOCALAPPDATA%\VideoDuplicates\
    cache_v3_1.sqlite
    cache_v3_3.sqlite
    cache_v3_6.sqlite
    settings.json
~~~

The cache stores paths, sizes, modification times, video metadata and visual fingerprints, not full video frames. Unchanged files with the same path and sampling mode reuse their fingerprints. Pair comparisons are recalculated. Sampling modes use separate databases.

**Upgrading from V0.3–V0.5:** those versions used the directory VideoDuplikate rather than VideoDuplicates. Close the app and back up your existing databases. If a corresponding cache file does not yet exist in the new directory, you can copy the matching cache_v3_*.sqlite file into it to reuse existing fingerprints. Do not overwrite an existing cache without backing it up. Version 0.7 reads compatible caches from both directories and can subsample finer grids. Sparse fingerprints are stored separately in a table in the six-second database.

## How matching works

Frames are sampled at regular intervals, converted to grayscale and scaled to 32 × 32 pixels. A discrete cosine transform produces a 63-bit perceptual hash. NumPy compares hash sequences using Hamming distance, votes for candidate time offsets and checks matching samples at those offsets.

The alignment requires at least three usable matching samples and at least 70% temporal overlap of the shorter sampled sequence. The similarity score is the proportion of matching usable samples, not a probability that files are identical.

### Known limitations

- Visual similarity is heuristic: false positives and false negatives are possible.
- Short, static, very dark, heavily edited or non-aligned videos can be missed.
- Time offsets are evaluated in whole sample intervals; arbitrary cuts are not guaranteed to match.
- Audio is not compared. Audio-only files can be valid even when no video stream is found.
- Unsupported codecs and access or decoding errors do not prove corruption.
- Resolution and bitrate do not necessarily reflect actual visual quality.
- Large collections still require pairwise comparisons and may take substantial time on the first scan.
- Ultra Turbo uses sparse OpenCV seeks and an approximate hash index, then verifies candidates using the existing dense matcher. It can miss duplicates, especially short or heavily trimmed clips, and does not guarantee detection of damaged sections. GPU decoding applies to dense verification, not the sparse pass. Keyframe-only decoding and GPU scaling are not implemented. Full modes retain all-pairs matching.

## Development and testing

- video_duplicates.py – GUI, fingerprinting, cache, comparison and file management
- translations.py – UI strings for all seven languages
- test_localization.py – language and live GUI regression checks
- Start.bat / Build_EXE.bat – Windows startup and build scripts
- requirements.txt – Python dependencies

Run the localization regression test in a graphical environment:

~~~bat
.venv\Scripts\python.exe test_localization.py
~~~

Version 0.6 localization tests passed in a Linux virtual display. Version 0.7 requires fresh regression and hardware performance testing. Actual Windows hardware acceleration, Recycle Bin behavior and executable packaging still require Windows testing.

## License

GNU General Public License v3. See [LICENSE](LICENSE). Third-party dependencies have their own licenses.
