# ffmpeg (not in git)

`ffmpeg.exe`, `ffprobe.exe` and `ffplay.exe` are **not committed** to the repository (they are
~110 MB each). Put them in this folder, next to the app:

```
D:\Archive Studio\ffmpeg\ffmpeg.exe
D:\Archive Studio\ffmpeg\ffprobe.exe
D:\Archive Studio\ffmpeg\ffplay.exe   (optional)
```

They come from the "essentials" static build at <https://www.gyan.dev/ffmpeg/builds/> (or any
recent ffmpeg build). `scripts\setup.ps1` downloads and extracts them automatically.

The app looks for ffmpeg here first, then in `<workspace>\tools\ffmpeg\`, then on `PATH`
(a path can also be pinned with `"ffmpeg": "C:\\path\\to\\ffmpeg.exe"` in
`%LOCALAPPDATA%\Archive Studio\config.json`).
