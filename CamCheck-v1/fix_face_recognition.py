#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Fix face_recognition library issue by trying different approaches
"""

import subprocess
import sys

def reinstall_face_recognition():
    """Try to reinstall face_recognition and its dependencies"""
    
    print("🔧 Attempting to fix face_recognition installation...")
    
    try:
        print("   Uninstalling face_recognition...")
        subprocess.run([sys.executable, "-m", "pip", "uninstall", "-y", "face_recognition"], 
                      capture_output=True, text=True)
        
        print("   Uninstalling dlib...")
        subprocess.run([sys.executable, "-m", "pip", "uninstall", "-y", "dlib"], 
                      capture_output=True, text=True)
        
        print("   Installing dlib...")
        result = subprocess.run([sys.executable, "-m", "pip", "install", "dlib"], 
                              capture_output=True, text=True)
        if result.returncode != 0:
            print(f"   ❌ dlib installation failed: {result.stderr}")
            return False
        
        print("   Installing face_recognition...")
        result = subprocess.run([sys.executable, "-m", "pip", "install", "face_recognition"], 
                              capture_output=True, text=True)
        if result.returncode != 0:
            print(f"   ❌ face_recognition installation failed: {result.stderr}")
            return False
            
        print("   ✅ Reinstallation completed successfully!")
        return True
        
    except Exception as e:
        print(f"   ❌ Reinstallation failed: {e}")
        return False

def test_after_reinstall():
    """Test face_recognition after reinstallation"""
    
    print("\n🧪 Testing after reinstallation...")
    
    try:
        import face_recognition
        import numpy as np
        
        # Create a simple test image
        img = np.full((480, 640, 3), 128, dtype=np.uint8)
        
        try:
            locations = face_recognition.face_locations(img)
            print(f"   ✅ Success: {len(locations)} faces")
            return True
        except Exception as e:
            print(f"   ❌ Still failing: {e}")
            return False
            
    except ImportError as e:
        print(f"   ❌ Cannot import face_recognition: {e}")
        return False

def create_workaround():
    """Create a workaround if face_recognition cannot be fixed"""
    
    print("\n🛠️ Creating workaround for face_recognition issue...")
    
    # Create a modified normalize function that might work
    workaround_code = '''
def normalize_image_for_face_recognition_workaround(image):
    """Workaround for face_recognition image type issue"""
    if image is None:
        return None
    
    # Convert to numpy array
    image = np.asarray(image)
    
    # Ensure it's the right format
    if len(image.shape) == 3 and image.shape[2] == 3:
        # Try multiple approaches
        approaches = [
            lambda img: img,  # Direct
            lambda img: cv2.cvtColor(img, cv2.COLOR_BGR2RGB),  # BGR to RGB
            lambda img: cv2.cvtColor(img, cv2.COLOR_RGB2BGR),  # RGB to BGR
        ]
        
        for i, approach in enumerate(approaches):
            try:
                test_img = approach(image)
                # Test if this format works
                face_recognition.face_locations(test_img)
                print(f"   ✅ Approach {i} works!")
                return test_img
            except:
                continue
    
    # If nothing works, return the original
    return image
'''
    
    print("   Workaround code created.")
    print("   You may need to:")
    print("   1. Reinstall face_recognition: pip uninstall face_recognition dlib && pip install dlib face_recognition")
    print("   2. Use a different face recognition library")
    print("   3. Check system compatibility")

if __name__ == "__main__":
    print("=" * 60)
    print("🔧 FACE RECOGNITION FIX ATTEMPT")
    print("=" * 60)
    
    # Try reinstallation
    if reinstall_face_recognition():
        if test_after_reinstall():
            print("\n🎉 SUCCESS: face_recognition is now working!")
        else:
            print("\n⚠️ Reinstallation didn't fix the issue.")
            create_workaround()
    else:
        print("\n❌ Reinstallation failed.")
        create_workaround()
    
    print("\n" + "=" * 60)
    print("📝 Alternative solutions:")
    print("   • Use OpenCV's built-in face detection")
    print("   • Try a different face recognition library")
    print("   • Check if the issue is system-specific")
    print("=" * 60)
