@echo off
echo Starting Blinder with the Vulkan backend

"%~dp0\blender" --gpu-backend vulkan
