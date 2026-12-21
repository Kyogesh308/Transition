#!/usr/bin/env bash
# Generates the small sample clips used by tests/test_export.py and tests/test_gui.py.
# Mixed sizes, frame rates, formats and audio layouts on purpose (one clip has no audio).
set -e
cd "$(dirname "$0")"; mkdir -p media; cd media
HD="colorspace=all=bt709:iall=bt709:format=yuv420p:range=tv"; HDT="-colorspace bt709 -color_primaries bt709 -color_trc bt709 -color_range tv"
SD="scale=out_color_matrix=bt601:out_range=tv,format=yuv420p"; SDT="-colorspace smpte170m -color_primaries smpte170m -color_trc smpte170m -color_range tv"
ffmpeg -v error -y -f lavfi -i "color=c=0xFF0000:s=1280x720:r=30:d=6,format=rgb24" -f lavfi -i "sine=f=440:r=44100:d=6" -vf $HD $HDT -c:v libx264 -c:a aac -shortest A_red.mp4
ffmpeg -v error -y -f lavfi -i "color=c=0x0000FF:s=640x480:r=25:d=5,format=rgb24,$SD" -f lavfi -i "sine=f=880:r=22050:d=5" -ac 1 $SDT -c:v libx264 -c:a aac -shortest B_blue.mp4
ffmpeg -v error -y -f lavfi -i "color=c=0x008000:s=1920x1080:r=24:d=4,format=rgb24" -vf $HD $HDT -c:v libx264 C_green_noaudio.mov
ffmpeg -v error -y -f lavfi -i "color=c=0xFFFF00:s=800x800:r=60:d=5,format=rgb24" -f lavfi -i "sine=f=660:r=48000:d=5" -vf $HD $HDT -c:v libx264 -c:a aac -shortest D_yellow.mkv
ffmpeg -v error -y -f lavfi -i "color=c=0xFFFFFF:s=640x360:r=30:d=0.5,format=rgb24,$SD" $SDT -c:v libx264 E_short.mp4
head -c 5000 A_red.mp4 > corrupt.mp4; echo "not a video" > fake.mp4
echo "Sample media written to $(pwd)"
