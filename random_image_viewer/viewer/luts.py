"""LUTs: read, applied (fast preview, full quality in pieces), the LUT controls.

A part of the main window (RandomImageViewer inherits LutMixin): the methods moved out of
main_window.py as they were, so `self` is the window and every other part's methods and
attributes are on it. See ARCHITECTURE.md, "The window in parts"."""
import os
import time

from PySide6.QtWidgets import QApplication, QFileDialog
from PySide6.QtGui import QPixmap, QPainter, QTransform
from PySide6.QtCore import Qt, QTimer, QSize
from random_image_viewer.image_utils import safe_load_pixmap, is_animated_image


class LutMixin:
    def load_cube_lut(self, file_path):
        """Load a CUBE format LUT file with safety checks - OPTIMIZED VERSION"""
        try:
            # Check LUT cache first for instant loading
            if file_path in self.lut_cache:
                print(f"LUT loaded from cache: {os.path.basename(file_path)}")
                self.status.showMessage(f"LUT loaded from cache: {os.path.basename(file_path)}")
                return self.lut_cache[file_path]
            
            # Check file size to prevent loading extremely large LUTs
            file_size = os.path.getsize(file_path)
            max_file_size = 50 * 1024 * 1024  # 50MB limit
            
            if file_size > max_file_size:
                print(f"LUT file too large: {file_size / (1024*1024):.1f}MB > {max_file_size / (1024*1024):.1f}MB")
                self.status.showMessage(f"LUT file too large: {os.path.basename(file_path)}")
                return None
            
            # Show loading status
            self.status.showMessage(f"Loading LUT: {os.path.basename(file_path)}...")
            QApplication.processEvents()  # Allow UI to update
            
            # OPTIMIZATION 1: Read entire file at once (faster than readlines)
            with open(file_path, 'r', encoding='utf-8', buffering=8192) as f:
                content = f.read()
            
            # OPTIMIZATION 2: Split lines once and filter in one pass
            lines = [line.strip() for line in content.split('\n') if line.strip() and not line.strip().startswith('#')]
            
            lut_size = 32  # Default size
            
            # OPTIMIZATION 3: Find LUT size quickly without parsing every line
            for line in lines:
                if line.startswith('LUT_3D_SIZE'):
                    lut_size = int(line.split()[-1])
                    # Safety check for LUT size
                    if lut_size > 256:
                        print(f"LUT size too large: {lut_size} > 256")
                        self.status.showMessage(f"LUT size too large: {lut_size}")
                        return None
                    break
            
            # OPTIMIZATION 4: Pre-allocate list for better performance
            expected_size = lut_size ** 3
            lut_data = []
            # Note: Python lists don't have reserve(), but we can hint the expected size
            
            # OPTIMIZATION 5: Batch process data lines only (skip metadata)
            data_lines = [line for line in lines 
                         if not line.startswith(('TITLE', 'LUT_3D_SIZE', 'DOMAIN_MIN', 'DOMAIN_MAX')) 
                         and ' ' in line]
            
            # OPTIMIZATION 6: Fast parsing with list comprehension and minimal error checking
            try:
                for line in data_lines:
                    parts = line.split()
                    if len(parts) >= 3:
                        # Direct float conversion - faster than try/except in loop
                        lut_data.append((float(parts[0]), float(parts[1]), float(parts[2])))
                        
                        # Early break when we have enough data
                        if len(lut_data) >= expected_size:
                            break
                            
            except (ValueError, IndexError) as e:
                print(f"Error parsing LUT data: {e}")
                self.status.showMessage(f"Error parsing LUT: {os.path.basename(file_path)}")
                return None
            
            # Verify we have the expected amount of data
            if len(lut_data) != expected_size:
                print(f"Warning: LUT size mismatch. Expected {expected_size}, got {len(lut_data)}")
                self.status.showMessage(f"Invalid LUT format: {os.path.basename(file_path)}")
                return None
            
            # OPTIMIZATION 7: Create optimized LUT structure
            lut_result = {
                'size': lut_size,
                'data': lut_data,
                'file_path': file_path,  # Store for cache identification
                'file_size': file_size   # Store for memory management
            }
            
            # OPTIMIZATION 8: Cache the loaded LUT for instant reuse
            self.lut_cache[file_path] = lut_result
            
            # OPTIMIZATION 9: Manage cache size to prevent memory issues
            if len(self.lut_cache) > 10:  # Keep max 10 LUTs cached
                # Remove oldest cache entries
                oldest_key = next(iter(self.lut_cache))
                del self.lut_cache[oldest_key]
                print(f"LUT cache: Removed {os.path.basename(oldest_key)} to free memory")
            
            print(f"LUT loaded successfully: {lut_size}³ ({len(lut_data)} entries)")
            self.status.showMessage(f"LUT loaded: {os.path.basename(file_path)} ({lut_size}³)")
            
            return lut_result
            
        except Exception as e:
            print(f"Error loading CUBE LUT {file_path}: {e}")
            self.status.showMessage(f"Error loading LUT: {os.path.basename(file_path)}")
            return None

    def apply_lut_to_image(self, pixmap, lut, strength=100):
        """Apply a 3D LUT to a pixmap with specified strength - SMART CACHING VERSION"""
        if not lut or not pixmap or pixmap.isNull():
            return pixmap
        
        try:
            # Create improved cache key that includes image dimensions for zoom awareness
            cache_key = f"lut_{id(pixmap)}_{pixmap.width()}x{pixmap.height()}_{lut['file_path']}_{strength}"
            
            # Check if we already processed this exact combination
            if hasattr(self, '_lut_process_cache') and cache_key in self._lut_process_cache:
                return self._lut_process_cache[cache_key]
            
            # Initialize LUT process cache if not exists
            if not hasattr(self, '_lut_process_cache'):
                self._lut_process_cache = {}
            
            # Adaptive processing based on image size
            image = pixmap.toImage()
            if image.isNull():
                return pixmap
            
            original_size = image.size()
            image_pixels = image.width() * image.height()
            
            # 🎨 IMPROVED QUALITY: Higher resolution limits for better quality
            # Dynamic max size based on image complexity - significantly increased for better quality
            if image_pixels > 16000000:  # Extremely large (>16MP)
                max_lut_size = 3840  # 4K resolution - still very high quality
            elif image_pixels > 8000000:  # Very large (>8MP)
                max_lut_size = 4096  # Full 4K quality
            elif image_pixels > 4000000:  # Large (>4MP)
                max_lut_size = 3200  # Higher quality for large images
            else:
                max_lut_size = 4096  # No scaling for smaller images - preserve full quality
            
            # Only scale down extremely large images, preserve quality as much as possible
            if image.width() > max_lut_size or image.height() > max_lut_size:
                scale_factor = min(max_lut_size / image.width(), max_lut_size / image.height())
                scaled_size = QSize(int(image.width() * scale_factor), int(image.height() * scale_factor))
                # 🎨 QUALITY: Use SmoothTransformation for highest quality scaling
                image = image.scaled(scaled_size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                is_scaled = True
            else:
                is_scaled = False
            
            # Convert to RGB32 format for processing
            if image.format() != image.Format.Format_RGB32:
                image = image.convertToFormat(image.Format.Format_RGB32)
            
            width = image.width()
            height = image.height()
            lut_size = lut['size']
            lut_data = lut['data']
            strength_factor = strength / 100.0
            
            # GPU ACCELERATION: Try GPU processing first
            if self.gpu_processor.is_available():
                gpu_result = self.gpu_processor.apply_lut_gpu(image, lut_data, lut_size, strength_factor)
                if gpu_result is not None:
                    # GPU processing successful
                    if is_scaled:
                        # 🎨 QUALITY: Use high-quality scaling when upscaling back to original size
                        gpu_result = gpu_result.scaled(original_size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                    
                    result_pixmap = QPixmap.fromImage(gpu_result)
                    
                    # 🎨 QUALITY: Smart cache management with higher limits for quality processing
                    # Reduce cache size since we're processing higher resolution images
                    max_cache_size = 4 if image_pixels < 2000000 else 2
                    if len(self._lut_process_cache) > max_cache_size:
                        oldest_key = next(iter(self._lut_process_cache))
                        del self._lut_process_cache[oldest_key]
                    
                    self._lut_process_cache[cache_key] = result_pixmap
                    
                    # ZOOM OPTIMIZATION: Cache the final processed image for fast zoom
                    self._last_processed_image = gpu_result.copy()
                    self._last_processed_has_lut = True if (self.lut_enabled and self.current_lut and self.lut_strength>0) else False
                    
                    return result_pixmap
                else:
                    print("✗ GPU LUT processing failed, falling back to CPU")
                    print("GPU processing failed, falling back to CPU")
            
            # FALLBACK: CPU processing when GPU is not available or fails
            
            # Choose processing method based on scaled image size
            scaled_pixels = width * height
            if scaled_pixels > 1500000:  # Still large after scaling
                # Use optimized fast mode for very large images
                self._apply_lut_optimized(image, lut_data, lut_size, strength_factor)
            else:
                # Use high quality mode for moderate sized images
                self._apply_lut_with_interpolation(image, lut_data, lut_size, strength_factor)
            
            # If we scaled down, scale back up to original size with quality
            if is_scaled:
                image = image.scaled(original_size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            
            result_pixmap = QPixmap.fromImage(image)
            
            # 🎨 QUALITY: Smart cache management - smaller cache for higher quality processing
            max_cache_size = 4 if image_pixels < 2000000 else 2
            if len(self._lut_process_cache) > max_cache_size:
                # Remove oldest entries
                oldest_key = next(iter(self._lut_process_cache))
                del self._lut_process_cache[oldest_key]
            
            self._lut_process_cache[cache_key] = result_pixmap
            
            # ZOOM OPTIMIZATION: Cache the final processed image for fast zoom  
            self._last_processed_image = image.copy()
            self._last_processed_has_lut = True if (self.lut_enabled and self.current_lut and self.lut_strength>0) else False
            
            return result_pixmap
            
        except Exception as e:
            print(f"Error applying LUT: {e}")
            return pixmap

    def clear_lut_cache(self):
        """Clear LUT processing cache to free memory and force GPU recompilation"""
        if hasattr(self, '_lut_process_cache'):
            self._lut_process_cache.clear()
        
        # Clear zoom optimization cache
        if hasattr(self, '_last_processed_image'):
            self._last_processed_image = None
        self._last_processed_has_lut = False

        # Invalidate the pre-built GIF LUT table so it is rebuilt on next frame
        if hasattr(self, '_gif_np_lut_key'):
            del self._gif_np_lut_key
        
        # Also clear enhancement and scaled caches to ensure fresh processing
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        
        # GPU processor will reinitialize on next use automatically via lazy init
        if hasattr(self, 'gpu_processor') and self.gpu_processor:
            self.gpu_processor._initialized = False
            self.gpu_processor.gpu_enabled = False
            
    def _apply_lut_optimized(self, image, lut_data, lut_size, strength_factor):
        """Optimized LUT application - faster but still good quality with progress"""
        width = image.width()
        height = image.height()
        
        # Use larger chunks for better performance
        chunk_size = 32  # Larger chunks for speed
        total_chunks = (height + chunk_size - 1) // chunk_size
        processed_chunks = 0
        
        for y_start in range(0, height, chunk_size):
            y_end = min(y_start + chunk_size, height)
            
            for y in range(y_start, y_end):
                scan_line = image.scanLine(y)
                
                # Process every 2nd pixel for speed, then interpolate
                for x in range(0, width, 2):
                    offset = x * 4
                    
                    # Read pixel bytes (BGRA order in Qt)
                    b = scan_line[offset]
                    g = scan_line[offset + 1] 
                    r = scan_line[offset + 2]
                    a = scan_line[offset + 3]
                    
                    # Normalize to 0-1 range
                    r_norm = r / 255.0
                    g_norm = g / 255.0
                    b_norm = b / 255.0
                    
                    # Use faster interpolation
                    lut_result = self._interpolate_lut_fast(r_norm, g_norm, b_norm, lut_data, lut_size)
                    
                    # Blend with original using strength factor
                    final_r = r_norm * (1.0 - strength_factor) + lut_result[0] * strength_factor
                    final_g = g_norm * (1.0 - strength_factor) + lut_result[1] * strength_factor
                    final_b = b_norm * (1.0 - strength_factor) + lut_result[2] * strength_factor
                    
                    # Clamp and convert back to bytes
                    final_r = max(0, min(255, int(final_r * 255 + 0.5)))
                    final_g = max(0, min(255, int(final_g * 255 + 0.5)))
                    final_b = max(0, min(255, int(final_b * 255 + 0.5)))
                    
                    # Write back to image (BGRA order)
                    scan_line[offset] = final_b
                    scan_line[offset + 1] = final_g
                    scan_line[offset + 2] = final_r
                    scan_line[offset + 3] = a
                    
                    # Fill the next pixel with interpolated values for speed
                    if x + 1 < width:
                        next_offset = (x + 1) * 4
                        scan_line[next_offset] = final_b
                        scan_line[next_offset + 1] = final_g
                        scan_line[next_offset + 2] = final_r
                        scan_line[next_offset + 3] = scan_line[next_offset + 3]  # Keep original alpha
            
            # Progress callback every few chunks to keep UI responsive
            processed_chunks += 1
            if hasattr(self, '_lut_progress_callback') and self._lut_progress_callback:
                if processed_chunks % 3 == 0:  # Update every 3 chunks
                    self._lut_progress_callback()  # Allow UI updates

    def _apply_lut_with_interpolation(self, image, lut_data, lut_size, strength_factor):
        """High-quality LUT application with trilinear interpolation"""
        width = image.width()
        height = image.height()
        
        # Process in smaller chunks for better performance while maintaining quality
        chunk_size = 16  # Smaller chunks for better cache performance
        
        for y_start in range(0, height, chunk_size):
            y_end = min(y_start + chunk_size, height)
            
            for y in range(y_start, y_end):
                scan_line = image.scanLine(y)
                
                for x in range(width):
                    offset = x * 4
                    
                    # Read pixel bytes (BGRA order in Qt)
                    b = scan_line[offset]
                    g = scan_line[offset + 1] 
                    r = scan_line[offset + 2]
                    a = scan_line[offset + 3]  # Preserve alpha
                    
                    # Normalize to 0-1 range
                    r_norm = r / 255.0
                    g_norm = g / 255.0
                    b_norm = b / 255.0
                    
                    # Apply LUT with trilinear interpolation for quality
                    lut_result = self._interpolate_lut_quality(r_norm, g_norm, b_norm, lut_data, lut_size)
                    
                    # Blend with original using strength factor
                    final_r = r_norm * (1.0 - strength_factor) + lut_result[0] * strength_factor
                    final_g = g_norm * (1.0 - strength_factor) + lut_result[1] * strength_factor
                    final_b = b_norm * (1.0 - strength_factor) + lut_result[2] * strength_factor
                    
                    # Clamp and convert back to bytes
                    final_r = max(0, min(255, int(final_r * 255 + 0.5)))
                    final_g = max(0, min(255, int(final_g * 255 + 0.5)))
                    final_b = max(0, min(255, int(final_b * 255 + 0.5)))
                    
                    # Write back to image (BGRA order)
                    scan_line[offset] = final_b
                    scan_line[offset + 1] = final_g
                    scan_line[offset + 2] = final_r
                    scan_line[offset + 3] = a  # Preserve alpha
    
    def _interpolate_lut_quality(self, r, g, b, lut_data, lut_size):
        """High-quality trilinear interpolation in 3D LUT"""
        # Scale to LUT coordinate space
        r_scaled = r * (lut_size - 1)
        g_scaled = g * (lut_size - 1)
        b_scaled = b * (lut_size - 1)
        
        # Get integer coordinates with bounds checking
        r_low = max(0, min(int(r_scaled), lut_size - 1))
        g_low = max(0, min(int(g_scaled), lut_size - 1))
        b_low = max(0, min(int(b_scaled), lut_size - 1))
        
        r_high = min(r_low + 1, lut_size - 1)
        g_high = min(g_low + 1, lut_size - 1)
        b_high = min(b_low + 1, lut_size - 1)
        
        # Get fractional parts for smooth interpolation
        r_frac = r_scaled - r_low
        g_frac = g_scaled - g_low
        b_frac = b_scaled - b_low
        
        # Helper function to safely get LUT value
        def get_lut_value(ri, gi, bi):
            try:
                idx = ri + gi * lut_size + bi * lut_size * lut_size
                if 0 <= idx < len(lut_data):
                    return lut_data[idx]
                else:
                    return (r, g, b)  # Fallback to original
            except (IndexError, ValueError):
                return (r, g, b)  # Fallback to original
        
        # Get 8 corner values for trilinear interpolation
        c000 = get_lut_value(r_low, g_low, b_low)
        c001 = get_lut_value(r_low, g_low, b_high)
        c010 = get_lut_value(r_low, g_high, b_low)
        c011 = get_lut_value(r_low, g_high, b_high)
        c100 = get_lut_value(r_high, g_low, b_low)
        c101 = get_lut_value(r_high, g_low, b_high)
        c110 = get_lut_value(r_high, g_high, b_low)
        c111 = get_lut_value(r_high, g_high, b_high)
        
        # Linear interpolation helper
        def lerp(a, b, t):
            return (
                a[0] * (1.0 - t) + b[0] * t,
                a[1] * (1.0 - t) + b[1] * t,
                a[2] * (1.0 - t) + b[2] * t
            )
        
        # Trilinear interpolation
        # Interpolate along b axis
        c00 = lerp(c000, c001, b_frac)
        c01 = lerp(c010, c011, b_frac)
        c10 = lerp(c100, c101, b_frac)
        c11 = lerp(c110, c111, b_frac)
        
        # Interpolate along g axis
        c0 = lerp(c00, c01, g_frac)
        c1 = lerp(c10, c11, g_frac)
        
        # Final interpolation along r axis
        result = lerp(c0, c1, r_frac)
        
        return result
        """Ultra-fast LUT application using lookup tables and nearest neighbor"""
        width = image.width()
        height = image.height()
        
        # Pre-build lookup table for common colors to avoid repeated calculations
        # Process in chunks for better cache performance
        chunk_size = 32  # Process 32 rows at a time
        
        for y_start in range(0, height, chunk_size):
            y_end = min(y_start + chunk_size, height)
            
            for y in range(y_start, y_end):
                scan_line = image.scanLine(y)
                
                # Process pixels in groups of 8 for better performance
                for x in range(0, width, 8):
                    x_end = min(x + 8, width)
                    
                    for px in range(x, x_end):
                        offset = px * 4
                        
                        # Read pixel bytes (BGRA order in Qt)
                        b = scan_line[offset]
                        g = scan_line[offset + 1] 
                        r = scan_line[offset + 2]
                        
                        # Use nearest neighbor for speed (no interpolation)
                        # Quantize to LUT grid directly
                        lut_r = min(int((r / 255.0) * (lut_size - 1) + 0.5), lut_size - 1)
                        lut_g = min(int((g / 255.0) * (lut_size - 1) + 0.5), lut_size - 1)
                        lut_b = min(int((b / 255.0) * (lut_size - 1) + 0.5), lut_size - 1)
                        
                        # Direct lookup - no interpolation for speed
                        idx = lut_r + lut_g * lut_size + lut_b * lut_size * lut_size
                        if 0 <= idx < len(lut_data):
                            new_r, new_g, new_b = lut_data[idx]
                        else:
                            new_r, new_g, new_b = r / 255.0, g / 255.0, b / 255.0
                        
                        # Apply strength blending (simplified)
                        if strength_factor < 1.0:
                            orig_r, orig_g, orig_b = r / 255.0, g / 255.0, b / 255.0
                            new_r = orig_r + (new_r - orig_r) * strength_factor
                            new_g = orig_g + (new_g - orig_g) * strength_factor
                            new_b = orig_b + (new_b - orig_b) * strength_factor
                        
                        # Convert back and clamp
                        final_r = max(0, min(255, int(new_r * 255)))
                        final_g = max(0, min(255, int(new_g * 255)))
                        final_b = max(0, min(255, int(new_b * 255)))
                        
                        # Write back
                        scan_line[offset] = final_b
                        scan_line[offset + 1] = final_g
                        scan_line[offset + 2] = final_r

    def _apply_lut_reduced_sampling(self, image, lut_data, lut_size, strength_factor):
        """Apply LUT with reduced sampling for very large LUTs"""
        width = image.width()
        height = image.height()
        
        # For large LUTs, sample every other pixel to maintain speed
        sample_rate = 2 if lut_size > 64 else 1
        
        for y in range(0, height, sample_rate):
            scan_line = image.scanLine(y)
            
            for x in range(0, width, sample_rate):
                offset = x * 4
                
                # Read pixel bytes
                b = scan_line[offset]
                g = scan_line[offset + 1] 
                r = scan_line[offset + 2]
                
                # Simple nearest neighbor lookup
                lut_r = min(int((r / 255.0) * (lut_size - 1)), lut_size - 1)
                lut_g = min(int((g / 255.0) * (lut_size - 1)), lut_size - 1)
                lut_b = min(int((b / 255.0) * (lut_size - 1)), lut_size - 1)
                
                idx = lut_r + lut_g * lut_size + lut_b * lut_size * lut_size
                if 0 <= idx < len(lut_data):
                    new_r, new_g, new_b = lut_data[idx]
                    
                    # Apply strength
                    if strength_factor < 1.0:
                        orig_r, orig_g, orig_b = r / 255.0, g / 255.0, b / 255.0
                        new_r = orig_r + (new_r - orig_r) * strength_factor
                        new_g = orig_g + (new_g - orig_g) * strength_factor
                        new_b = orig_b + (new_b - orig_b) * strength_factor
                    
                    # Convert and write back
                    final_r = max(0, min(255, int(new_r * 255)))
                    final_g = max(0, min(255, int(new_g * 255)))
                    final_b = max(0, min(255, int(new_b * 255)))
                    
                    scan_line[offset] = final_b
                    scan_line[offset + 1] = final_g
                    scan_line[offset + 2] = final_r
                    
                    # Fill in skipped pixels if sampling
                    if sample_rate > 1:
                        # Copy to adjacent pixels for smoother result
                        for dx in range(1, min(sample_rate, width - x)):
                            next_offset = (x + dx) * 4
                            scan_line[next_offset] = final_b
                            scan_line[next_offset + 1] = final_g
                            scan_line[next_offset + 2] = final_r
            
            # Fill in skipped rows if sampling
            if sample_rate > 1 and y + 1 < height:
                next_scan_line = image.scanLine(y + 1)
                # Copy the processed row to the next row for smoother result
                for i in range(width * 4):
                    next_scan_line[i] = scan_line[i]

    def _interpolate_lut_fast(self, r, g, b, lut_data, lut_size):
        """Optimized trilinear interpolation in 3D LUT"""
        # Scale to LUT coordinate space
        r_scaled = r * (lut_size - 1)
        g_scaled = g * (lut_size - 1)
        b_scaled = b * (lut_size - 1)
        
        # Get integer coordinates with bounds checking
        r_low = max(0, min(int(r_scaled), lut_size - 1))
        g_low = max(0, min(int(g_scaled), lut_size - 1))
        b_low = max(0, min(int(b_scaled), lut_size - 1))
        
        r_high = min(r_low + 1, lut_size - 1)
        g_high = min(g_low + 1, lut_size - 1)
        b_high = min(b_low + 1, lut_size - 1)
        
        # Get fractional parts
        r_frac = r_scaled - r_low
        g_frac = g_scaled - g_low
        b_frac = b_scaled - b_low
        
        # Pre-calculate indices for better performance
        try:
            idx000 = r_low + g_low * lut_size + b_low * lut_size * lut_size
            idx001 = r_low + g_low * lut_size + b_high * lut_size * lut_size
            idx010 = r_low + g_high * lut_size + b_low * lut_size * lut_size
            idx011 = r_low + g_high * lut_size + b_high * lut_size * lut_size
            idx100 = r_high + g_low * lut_size + b_low * lut_size * lut_size
            idx101 = r_high + g_low * lut_size + b_high * lut_size * lut_size
            idx110 = r_high + g_high * lut_size + b_low * lut_size * lut_size
            idx111 = r_high + g_high * lut_size + b_high * lut_size * lut_size
            
            # Get 8 corner values with bounds checking
            c000 = lut_data[idx000] if 0 <= idx000 < len(lut_data) else (r, g, b)
            c001 = lut_data[idx001] if 0 <= idx001 < len(lut_data) else (r, g, b)
            c010 = lut_data[idx010] if 0 <= idx010 < len(lut_data) else (r, g, b)
            c011 = lut_data[idx011] if 0 <= idx011 < len(lut_data) else (r, g, b)
            c100 = lut_data[idx100] if 0 <= idx100 < len(lut_data) else (r, g, b)
            c101 = lut_data[idx101] if 0 <= idx101 < len(lut_data) else (r, g, b)
            c110 = lut_data[idx110] if 0 <= idx110 < len(lut_data) else (r, g, b)
            c111 = lut_data[idx111] if 0 <= idx111 < len(lut_data) else (r, g, b)
            
            # Trilinear interpolation - optimized calculations
            # Interpolate along b axis
            c00_r = c000[0] + (c001[0] - c000[0]) * b_frac
            c00_g = c000[1] + (c001[1] - c000[1]) * b_frac
            c00_b = c000[2] + (c001[2] - c000[2]) * b_frac
            
            c01_r = c010[0] + (c011[0] - c010[0]) * b_frac
            c01_g = c010[1] + (c011[1] - c010[1]) * b_frac
            c01_b = c010[2] + (c011[2] - c010[2]) * b_frac
            
            c10_r = c100[0] + (c101[0] - c100[0]) * b_frac
            c10_g = c100[1] + (c101[1] - c100[1]) * b_frac
            c10_b = c100[2] + (c101[2] - c100[2]) * b_frac
            
            c11_r = c110[0] + (c111[0] - c110[0]) * b_frac
            c11_g = c110[1] + (c111[1] - c110[1]) * b_frac
            c11_b = c110[2] + (c111[2] - c110[2]) * b_frac
            
            # Interpolate along g axis
            c0_r = c00_r + (c01_r - c00_r) * g_frac
            c0_g = c00_g + (c01_g - c00_g) * g_frac
            c0_b = c00_b + (c01_b - c00_b) * g_frac
            
            c1_r = c10_r + (c11_r - c10_r) * g_frac
            c1_g = c10_g + (c11_g - c10_g) * g_frac
            c1_b = c10_b + (c11_b - c10_b) * g_frac
            
            # Final interpolation along r axis
            result_r = c0_r + (c1_r - c0_r) * r_frac
            result_g = c0_g + (c1_g - c0_g) * r_frac
            result_b = c0_b + (c1_b - c0_b) * r_frac
            
            return (result_r, result_g, result_b)
            
        except (IndexError, ValueError):
            # Fallback to original values if interpolation fails
            return (r, g, b)

    def _interpolate_lut(self, r, g, b, lut_data, lut_size):
        """Trilinear interpolation in 3D LUT"""
        # Scale to LUT coordinate space
        r_scaled = r * (lut_size - 1)
        g_scaled = g * (lut_size - 1)
        b_scaled = b * (lut_size - 1)
        
        # Get integer coordinates
        r_low = int(r_scaled)
        g_low = int(g_scaled)
        b_low = int(b_scaled)
        
        r_high = min(r_low + 1, lut_size - 1)
        g_high = min(g_low + 1, lut_size - 1)
        b_high = min(b_low + 1, lut_size - 1)
        
        # Get fractional parts
        r_frac = r_scaled - r_low
        g_frac = g_scaled - g_low
        b_frac = b_scaled - b_low
        
        # Trilinear interpolation
        def get_lut_value(ri, gi, bi):
            index = ri + gi * lut_size + bi * lut_size * lut_size
            if 0 <= index < len(lut_data):
                return lut_data[index]
            return (r, g, b)  # Fallback to original
        
        # Get 8 corner values
        c000 = get_lut_value(r_low, g_low, b_low)
        c001 = get_lut_value(r_low, g_low, b_high)
        c010 = get_lut_value(r_low, g_high, b_low)
        c011 = get_lut_value(r_low, g_high, b_high)
        c100 = get_lut_value(r_high, g_low, b_low)
        c101 = get_lut_value(r_high, g_low, b_high)
        c110 = get_lut_value(r_high, g_high, b_low)
        c111 = get_lut_value(r_high, g_high, b_high)
        
        # Interpolate along each axis
        def lerp(a, b, t):
            return tuple(a[i] + (b[i] - a[i]) * t for i in range(3))
        
        # Interpolate along b axis
        c00 = lerp(c000, c001, b_frac)
        c01 = lerp(c010, c011, b_frac)
        c10 = lerp(c100, c101, b_frac)
        c11 = lerp(c110, c111, b_frac)
        
        # Interpolate along g axis
        c0 = lerp(c00, c01, g_frac)
        c1 = lerp(c10, c11, g_frac)
        
        # Final interpolation along r axis
        result = lerp(c0, c1, r_frac)
        
        return result

    @staticmethod
    def _lut_relpath(full_path, folder_path):
        """Path of ``full_path`` relative to ``folder_path``.

        LUT paths come from ``os.walk(folder_path)`` so they start with the
        folder verbatim; slicing the prefix off is ~50x cheaper than
        ``os.path.relpath`` (which normalises both paths on every call) and
        this runs once per LUT - thousands of times - at startup and on
        every LUT selection.
        """
        prefix = folder_path if folder_path.endswith(('\\', '/')) else folder_path + os.sep
        if full_path.startswith(prefix):
            return full_path[len(prefix):]
        return os.path.relpath(full_path, folder_path)

    def _lut_display_name(self, lut_file):
        """Combo-box name of a LUT: relative path, forward slashes, no .cube."""
        display_name = os.path.splitext(
            self._lut_relpath(lut_file, self.lut_folder))[0].replace('\\', '/')
        # If it's just a filename (no subfolder), show only the name
        if '/' not in display_name:
            display_name = os.path.basename(display_name)
        return display_name

    def scan_lut_folder(self, folder_path):
        """Scan a folder and its subfolders for CUBE LUT files"""
        if not folder_path or not os.path.exists(folder_path):
            return []

        lut_files = []
        try:
            # Walk through all subdirectories to find .cube files
            for root, dirs, files in os.walk(folder_path):
                for file in files:
                    if file.lower().endswith('.cube'):
                        full_path = os.path.join(root, file)
                        lut_files.append(full_path)

            # Sort: first by first-level folder (relative to root), then by filename
            def lut_sort_key(full_path):
                rel = self._lut_relpath(full_path, folder_path)
                parts = rel.split(os.sep)
                if len(parts) == 1:
                    # File directly in root: group key empty so it appears before folder groups
                    return ("", parts[0].lower())
                first_folder = parts[0].lower()
                filename = parts[-1].lower()
                return (first_folder, filename)
            lut_files.sort(key=lut_sort_key)
            
            print(f"Found {len(lut_files)} CUBE LUT files in {folder_path} and subfolders")
            
        except Exception as e:
            print(f"Error scanning LUT folder: {e}")
        
        return lut_files

    def choose_lut_folder(self):
        """Choose a folder containing CUBE LUT files"""
        # Prefer previously chosen LUT folder; else default LUT path; else ONLY then fall back to image folder
        if self.lut_folder and os.path.isdir(self.lut_folder):
            start_dir = self.lut_folder
        elif hasattr(self, 'default_lut_path') and self.default_lut_path and os.path.isdir(self.default_lut_path):
            start_dir = self.default_lut_path
        elif self.folder and os.path.isdir(self.folder):
            start_dir = self.folder  # final fallback
        else:
            start_dir = ""

        folder = QFileDialog.getExistingDirectory(self, "Select LUT Folder (will search subfolders)", start_dir)
        if folder:
            self.lut_folder = folder
            
            # Show scanning status
            self.status.showMessage(f"Scanning {os.path.basename(folder)} and subfolders for CUBE files...")
            QApplication.processEvents()  # Allow UI to update
            
            self.lut_files = self.scan_lut_folder(folder)
            self.update_lut_combo()
            
            # Count subfolders searched
            subfolder_count = 0
            try:
                for root, dirs, files in os.walk(folder):
                    if root != folder:  # Don't count the root folder itself
                        subfolder_count += 1
            except:
                subfolder_count = 0
            
            if subfolder_count > 0:
                self.status.showMessage(f"Found {len(self.lut_files)} LUT files in {os.path.basename(folder)} (+{subfolder_count} subfolders)")
            else:
                self.status.showMessage(f"Found {len(self.lut_files)} LUT files in {os.path.basename(folder)}")

    def _update_lut_item_tooltips(self):
        """Update the LUT combo tooltip to show the currently applied LUT."""
        if not hasattr(self, 'lut_combo'):
            return
        applied = getattr(self, 'current_lut_name', 'None') or 'None'
        if applied and applied != 'None':
            tip = f"Select LUT  (applied: {applied})"
        else:
            tip = "Select LUT"
        self.lut_combo.setToolTip(tip)

    def update_lut_combo(self):
        """Update the LUT combo box with available LUT files"""
        if hasattr(self, 'lut_combo'):
            self.lut_combo.blockSignals(True)
            self.lut_combo.clear()
            self.lut_combo.addItem("None")
            # One addItems() call instead of thousands of addItem() round-trips.
            self.lut_combo.addItems(
                [self._lut_display_name(f) for f in self.lut_files])
            self.lut_combo.blockSignals(False)
            self._update_lut_item_tooltips()

    def apply_selected_lut(self, lut_name):
        """Apply the selected LUT from the combo box with fast preview"""
        if lut_name == "None" or not lut_name:
            self.current_lut = None
            self.current_lut_name = "None"
            self.lut_enabled = False  # Disable LUT when "None" is selected
            self.status.showMessage("LUT disabled")
            # Sync toggle button state
            if hasattr(self, 'lut_toggle_btn'):
                self.lut_toggle_btn.blockSignals(True)
                self.lut_toggle_btn.setChecked(False)
                self.lut_toggle_btn.blockSignals(False)
        else:
            # Show loading status immediately
            self.status.showMessage(f"Loading LUT: {lut_name}...")
            QApplication.processEvents()  # Allow UI to update
            
            # Find the full path for this LUT name (handling subfolder structure)
            lut_file_found = None
            # Normalise the requested name so legacy/persisted raw paths (with
            # backslashes and/or a .cube extension) still resolve.
            requested = os.path.splitext(lut_name)[0].replace('\\', '/')
            for lut_file in self.lut_files:
                # Same display name format as in update_lut_combo
                display_name = self._lut_display_name(lut_file)
                if display_name == lut_name or display_name == requested:
                    lut_file_found = lut_file
                    break
            
            if lut_file_found:
                # Check if LUT is already cached
                if hasattr(self, 'lut_cache') and lut_file_found in self.lut_cache:
                    self.current_lut = self.lut_cache[lut_file_found]
                    self.current_lut_name = lut_name
                    lut_size = self.current_lut['size']
                    self.status.showMessage(f"LUT loaded (cached): {lut_name} ({lut_size}³)")
                else:
                    # Load new LUT
                    self.current_lut = self.load_cube_lut(lut_file_found)
                    self.current_lut_name = lut_name
                    
                    # Cache the loaded LUT
                    if not hasattr(self, 'lut_cache'):
                        self.lut_cache = {}
                    if self.current_lut:
                        self.lut_cache[lut_file_found] = self.current_lut
                        lut_size = self.current_lut['size']
                        self.status.showMessage(f"LUT loaded: {lut_name} ({lut_size}³)")
                    else:
                        self.status.showMessage(f"Failed to load LUT: {lut_name}")
                        self.current_lut_name = "None"
                        self.lut_enabled = False  # Disable when LUT fails to load
                        # Reset combo box to "None" if loading failed
                        if hasattr(self, 'lut_combo'):
                            self.lut_combo.blockSignals(True)
                            self.lut_combo.setCurrentText("None")
                            self.lut_combo.blockSignals(False)
            else:
                self.status.showMessage(f"LUT file not found: {lut_name}")
                self.current_lut = None
                self.current_lut_name = "None"
                self.lut_enabled = False  # Disable when LUT file not found
            # Sync toggle button state when a LUT successfully loaded
            if self.current_lut_name != "None" and hasattr(self, 'lut_toggle_btn'):
                self.lut_toggle_btn.blockSignals(True)
                self.lut_toggle_btn.setChecked(True)
                self.lut_toggle_btn.blockSignals(False)
                # IMPORTANT: Also set the internal enabled flag when LUT is loaded
                self.lut_enabled = True
        
        # Clear caches and update display with progressive preview
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        if hasattr(self, '_lut_process_cache'):
            self._lut_process_cache.clear()  # Clear LUT cache when LUT changes
        
        # CRITICAL: Clear zoom optimization cache when LUT changes to prevent wrong LUT being applied during pan/zoom
        if hasattr(self, '_last_processed_image'):
            self._last_processed_image = None
        self._last_processed_has_lut = False
        
        if self.current_image:
            # Use unified processing pipeline for consistency
            self.display_image(self.current_image)
            if self.current_lut and self.lut_enabled:
                lut_name_display = self.current_lut_name if self.current_lut_name != "None" else "LUT"
                self.status.showMessage(f"{lut_name_display} applied")
        self._update_lut_item_tooltips()

    def toggle_lut_enabled(self, checked):
        """Toggle current LUT on/off without losing selection."""
        # If turning off, remember current selection (if any) and switch combo to None
        if not checked:
            self.lut_enabled = False
            if getattr(self, 'current_lut_name', 'None') != 'None':
                self._saved_lut_selection = self.current_lut_name
            if hasattr(self, 'lut_combo'):
                self.lut_combo.blockSignals(True)
                self.lut_combo.setCurrentText("None")
                self.lut_combo.blockSignals(False)
            self.apply_selected_lut("None")
            # Force immediate redraw WITHOUT LUT (previous enhanced cache may contain LUT-applied pixmaps)
            try:
                if hasattr(self, 'enhancement_cache'): self.enhancement_cache.clear()
                if hasattr(self, 'scaled_cache'): self.scaled_cache.clear()
                if hasattr(self, '_lut_process_cache'): self._lut_process_cache.clear()
                if hasattr(self, '_last_processed_image'): self._last_processed_image = None
                self._last_processed_has_lut = False
                # Do NOT clear base pixmap_cache so we avoid re-reading image from disk
                if self.current_image:
                    self.display_image(self.current_image)
            except Exception as e:
                print(f"toggle_lut_enabled redraw failure: {e}")
            return
        # Turning on: restore previously saved selection if available
        self.lut_enabled = True
        target = getattr(self, '_saved_lut_selection', None)
        if target and hasattr(self, 'lut_combo'):
            if self.lut_combo.findText(target) >= 0:
                self.lut_combo.blockSignals(True)
                self.lut_combo.setCurrentText(target)
                self.lut_combo.blockSignals(False)
                self.apply_selected_lut(target)
                return
        # If no saved selection, do nothing (button will remain on but no LUT)
        if hasattr(self, 'lut_toggle_btn') and self.current_lut_name == 'None':
            # No LUT to enable; uncheck to reflect reality
            self.lut_toggle_btn.blockSignals(True)
            self.lut_toggle_btn.setChecked(False)
            self.lut_toggle_btn.blockSignals(False)

    def _create_fast_lut_preview(self):
        """Create an instant high-quality preview optimized for display size"""
        if not self.current_image or not self.current_lut:
            print("DEBUG: No current image or LUT for preview")
            return
        if self._studio_fx_picture_only() or self._fx_projected():
            # ◧ the canvas stays out of the effects: the full redraw does that
            self.display_image(self.current_image)
            return
            
        try:
            # Load base image quickly
            if self.current_image in self.pixmap_cache:
                base_pixmap = self.pixmap_cache[self.current_image]
            else:
                base_pixmap, error = safe_load_pixmap(self.current_image)
                if error:
                    return
            base_pixmap = self._studio_sheet(base_pixmap)

            # ENHANCED PREVIEW SIZING: When lines are present, maintain higher quality
            has_lines = (self.lines_visible and 
                        (self.has_marks()))
            
            display_width = self.image_label.width()
            display_height = self.image_label.height()
            zoom_factor = getattr(self.image_label, 'zoom_factor', 1.0)
            
            # Calculate the effective display size considering zoom
            effective_width = int(display_width * zoom_factor)
            effective_height = int(display_height * zoom_factor)
            
            # IMPROVED QUALITY: Use higher resolution preview when lines are present
            if has_lines:
                # When lines are present, use higher quality to maintain line clarity
                if effective_width > 1200 or effective_height > 800:
                    # Very high quality for large displays with lines
                    preview_size = min(1600, 
                                     int(base_pixmap.width() * 0.8), 
                                     int(base_pixmap.height() * 0.8))
                elif effective_width > 800 or effective_height > 600:
                    # High quality for medium displays with lines
                    preview_size = min(1200, 
                                     int(base_pixmap.width() * 0.75), 
                                     int(base_pixmap.height() * 0.75))
                else:
                    # Medium quality for smaller displays with lines
                    preview_size = min(900, 
                                     int(base_pixmap.width() * 0.6), 
                                     int(base_pixmap.height() * 0.6))
                transform_quality = Qt.SmoothTransformation  # Always use smooth for lines
            else:
                # Standard quality sizing for no lines
                if effective_width > 1200 or effective_height > 800:
                    preview_size = min(1200, 
                                     int(base_pixmap.width() * 0.67), 
                                     int(base_pixmap.height() * 0.67))
                    transform_quality = Qt.SmoothTransformation
                elif effective_width > 800 or effective_height > 600:
                    preview_size = min(900, 
                                     base_pixmap.width() // 2, 
                                     base_pixmap.height() // 2)
                    transform_quality = Qt.SmoothTransformation
                else:
                    preview_size = min(600, 
                                     base_pixmap.width() // 3, 
                                     base_pixmap.height() // 3)
                    transform_quality = Qt.FastTransformation
            
            # Scale with appropriate quality
            fast_preview = base_pixmap.scaled(
                preview_size, preview_size,
                Qt.KeepAspectRatio, transform_quality
            )
            
            # IMPORTANT: Apply LUT using GPU acceleration when available
            lut_dict = {
                'data': self.current_lut['data'],
                'size': self.current_lut['size'],
                'file_path': getattr(self.current_lut, 'file_path', 'preview')
            }
            
            # Use GPU acceleration for preview if available - ENHANCED for lines
            if (self.gpu_processor.is_available() and 
                fast_preview.width() * fast_preview.height() > 150000) or \
               (has_lines and self.gpu_processor.is_available() and 
                fast_preview.width() * fast_preview.height() > 50000):
                
                # Force GPU for previews with lines (much lower threshold)
                print(f"Using GPU for fast LUT preview ({fast_preview.width()}x{fast_preview.height()}, lines: {has_lines})")
                
                # Convert pixmap to image for GPU processing
                preview_image = fast_preview.toImage()
                if preview_image.format() != preview_image.Format.Format_RGB32:
                    preview_image = preview_image.convertToFormat(preview_image.Format.Format_RGB32)
                
                # Apply LUT using GPU
                gpu_result = self.gpu_processor.apply_lut_gpu(
                    preview_image, 
                    lut_dict['data'], 
                    lut_dict['size'], 
                    self.lut_strength / 100.0
                )
                
                if gpu_result is not None:
                    fast_preview = QPixmap.fromImage(gpu_result)
                else:
                    # Fallback to CPU if GPU fails
                    print("GPU preview failed, falling back to CPU")
                    fast_preview = self.apply_lut_to_image(fast_preview, lut_dict, self.lut_strength)
            else:
                # Use CPU LUT processing for smaller previews
                fast_preview = self.apply_lut_to_image(fast_preview, lut_dict, self.lut_strength)
            
            # Apply basic transformations (rotation, flips) with appropriate quality
            fast_preview = self._apply_quick_transforms(fast_preview, transform_quality)
            
            # Scale to display size and show immediately
            final_preview = self._scale_pixmap(fast_preview, self.current_image)
            # Apply lines after LUT preview scaling if they should be visible
            if (self.lines_visible and (self.has_marks())):
                # Temporarily set pixmap then fast overlay
                self.image_label.setPixmap(final_preview)
                if hasattr(self, '_fast_line_update'):
                    self._fast_line_update()
                else:
                    final_preview = self._add_lines_to_pixmap(final_preview)
            else:
                self.image_label.setPixmap(final_preview)
            QApplication.processEvents()
            
        except Exception as e:
            print(f"Error creating fast preview: {e}")
            import traceback
            traceback.print_exc()

    def _apply_full_quality_lut(self):
        """Apply full quality LUT processing asynchronously to prevent freezing"""
        if not self.current_image or not self.current_lut:
            return
            
        try:
            # Update status to show full quality processing
            lut_name = self.current_lut_name if self.current_lut_name != "None" else "LUT"
            self.status.showMessage(f"Applying {lut_name}... (full quality)")
            QApplication.processEvents()
            
            # Start async chunked processing to prevent any freezing
            self._start_async_lut_processing()
            
        except Exception as e:
            print(f"Error in full quality LUT processing: {e}")
            self.status.showMessage("LUT processing error - using preview")

    def _start_async_lut_processing(self):
        """Start asynchronous LUT processing to prevent any UI freezing"""
        if not self.current_image or not self.current_lut:
            return
        if self._studio_fx_picture_only() or self._fx_projected():
            self.display_image(self.current_image)     # ◧ see _studio_fx_picture_only
            return

        # Check if we're already processing the same image/LUT combination
        current_cache_key = self._get_lut_cache_key()
        if (hasattr(self, '_async_processing_state') and 
            self._async_processing_state and 
            hasattr(self._async_processing_state, 'cache_key') and
            self._async_processing_state['cache_key'] == current_cache_key):
            # Already processing the same LUT combination - don't restart
            print("LUT processing already in progress for this image/LUT combination")
            return
        
        # Stop any existing processing for different image/LUT combination
        if hasattr(self, '_async_processing_state') and self._async_processing_state:
            if hasattr(self, '_async_processing_timer'):
                self._async_processing_timer.stop()
            self._async_processing_state = None
            
        try:
            # Load base image
            if self.current_image in self.pixmap_cache:
                base_pixmap = self.pixmap_cache[self.current_image]
            else:
                base_pixmap, error = safe_load_pixmap(self.current_image)
                if error:
                    self.status.showMessage("Error loading image for LUT processing")
                    return
                # Cache the loaded image
                self._manage_cache(self.pixmap_cache, self.current_image, base_pixmap)
            base_pixmap = self._studio_sheet(base_pixmap)

            # Convert to image for processing
            image = base_pixmap.toImage()
            if image.format() != image.Format.Format_RGB32:
                image = image.convertToFormat(image.Format.Format_RGB32)
            
            # GPU ACCELERATION: Try GPU processing first - LOWER threshold for better performance
            # Use GPU for any image larger than 250k pixels (500x500) - especially important with lines
            gpu_threshold = 250000  # Reduced from 500,000 to ensure GPU is used more often
            
            # IMPORTANT: Use GPU processing even when lines are present
            has_lines = (self.lines_visible and 
                        (self.has_marks()))
            
            # If lines are present, FORCE GPU processing for better performance (no freezing)
            if has_lines:
                gpu_threshold = 50000  # Very aggressive threshold when lines are present
                print(f"Lines detected - using very aggressive GPU processing (threshold: {gpu_threshold})")
            else:
                gpu_threshold = 150000  # Still lower than default for better performance
            
            if self.gpu_processor.is_available() and image.width() * image.height() > gpu_threshold:
                print(f"Using GPU for async LUT processing ({image.width()}x{image.height()}, lines: {has_lines})")
                
                # Use GPU processing
                lut_data = self.current_lut['data']
                lut_size = self.current_lut['size']
                strength_factor = self.lut_strength / 100.0
                
                try:
                    processed_image = self.gpu_processor.apply_lut_gpu(image, lut_data, lut_size, strength_factor)
                    if processed_image is not None:
                        # GPU processing successful - convert to pixmap and finalize immediately
                        processed_pixmap = QPixmap.fromImage(processed_image)
                        
                        # Store final processing state for finalization
                        self._final_processing_state = {
                            'pixmap': processed_pixmap,
                            'processing_time': 0.1  # GPU is very fast
                        }
                        
                        # Update status and finalize immediately
                        if has_lines:
                            self.status.showMessage("GPU LUT processing complete (with lines) - finalizing...")
                        else:
                            self.status.showMessage("GPU LUT processing complete - finalizing...")
                        QApplication.processEvents()
                        
                        # Call finalization directly - no delay needed for GPU
                        self._async_finalize_step()
                        return
                except Exception as e:
                    print(f"GPU async processing failed: {e}, falling back to CPU")
            else:
                # Debug: Show why GPU wasn't used
                if not self.gpu_processor.is_available():
                    print("GPU not available - using CPU processing")
                    print(f"GPU status: {self.gpu_processor.get_device_info()}")
                else:
                    print(f"Image too small for GPU processing: {image.width() * image.height()} pixels (threshold: {gpu_threshold}, lines: {has_lines})")
                    print(f"GPU device available: {self.gpu_processor.get_device_info()}")
            
            # FALLBACK: CPU async processing with enhanced chunking when lines are present
            print(f"Starting CPU async processing (lines present: {has_lines})")
            
            # When lines are present, use smaller chunks to prevent freezing
            chunk_size = 4 if has_lines else 8  # Smaller chunks when lines are present
            
            # Setup async processing state with cache key tracking
            self._async_processing_state = {
                'image': image,
                'width': image.width(),
                'height': image.height(),
                'current_row': 0,
                'total_rows': image.height(),
                'chunk_size': chunk_size,  # Use smaller chunks when lines are present
                'lut_data': self.current_lut['data'],
                'lut_size': self.current_lut['size'],
                'strength_factor': self.lut_strength / 100.0,
                'start_time': time.time(),
                'cache_key': current_cache_key  # Track what we're processing
            }
            
            # Start the async processing timer
            if not hasattr(self, '_async_processing_timer'):
                self._async_processing_timer = QTimer()
                self._async_processing_timer.timeout.connect(self._process_lut_chunk)
            
            # Process first chunk immediately, then continue with timer
            self._process_lut_chunk()
            self._async_processing_timer.start(1)  # 1ms interval for smooth processing
            
        except Exception as e:
            print(f"Error starting async LUT processing: {e}")
            import traceback
            traceback.print_exc()
    
    def _process_lut_chunk(self):
        """Process a small chunk of the image asynchronously"""
        if not hasattr(self, '_async_processing_state') or not self._async_processing_state:
            if hasattr(self, '_async_processing_timer'):
                self._async_processing_timer.stop()
            return
            
        try:
            state = self._async_processing_state
            image = state['image']
            current_row = state['current_row']
            chunk_size = state['chunk_size']
            width = state['width']
            height = state['height']
            lut_data = state['lut_data']
            lut_size = state['lut_size']
            strength_factor = state['strength_factor']
            
            # Process chunk_size rows with yield points for responsiveness
            end_row = min(current_row + chunk_size, height)
            
            # Check if lines are present for more frequent yield points
            has_lines = (self.lines_visible and 
                        (self.has_marks()))
            pixels_processed = 0
            yield_frequency = 2000 if has_lines else 5000  # More frequent yields with lines
            
            for y in range(current_row, end_row):
                scan_line = image.scanLine(y)
                
                for x in range(width):
                    offset = x * 4
                    
                    # Read pixel bytes (BGRA order in Qt)
                    b = scan_line[offset]
                    g = scan_line[offset + 1] 
                    r = scan_line[offset + 2]
                    a = scan_line[offset + 3]
                    
                    # Normalize to 0-1 range
                    r_norm = r / 255.0
                    g_norm = g / 255.0
                    b_norm = b / 255.0
                    
                    # Apply LUT with quality interpolation
                    lut_result = self._interpolate_lut_quality(r_norm, g_norm, b_norm, lut_data, lut_size)
                    
                    # Blend with original using strength factor
                    final_r = r_norm * (1.0 - strength_factor) + lut_result[0] * strength_factor
                    final_g = g_norm * (1.0 - strength_factor) + lut_result[1] * strength_factor
                    final_b = b_norm * (1.0 - strength_factor) + lut_result[2] * strength_factor
                    
                    # Clamp and convert back to bytes
                    final_r = max(0, min(255, int(final_r * 255 + 0.5)))
                    final_g = max(0, min(255, int(final_g * 255 + 0.5)))
                    final_b = max(0, min(255, int(final_b * 255 + 0.5)))
                    
                    # Write back to image (BGRA order)
                    scan_line[offset] = final_b
                    scan_line[offset + 1] = final_g
                    scan_line[offset + 2] = final_r
                    scan_line[offset + 3] = a
                    
                    # Yield control more frequently when lines are present
                    pixels_processed += 1
                    if pixels_processed >= yield_frequency:
                        # Allow Qt event processing to prevent freezing
                        QApplication.processEvents()
                        pixels_processed = 0
            
            # Update progress
            state['current_row'] = end_row
            progress = (end_row / height) * 100
            
            # Update status every few chunks
            if end_row % (chunk_size * 3) == 0 or end_row >= height:
                lut_name = self.current_lut_name if self.current_lut_name != "None" else "LUT"
                self.status.showMessage(f"Applying {lut_name}... {progress:.0f}%")
            
            # Check if processing is complete
            if end_row >= height:
                self._finish_async_lut_processing()
                
        except Exception as e:
            print(f"Error in LUT chunk processing: {e}")
            import traceback
            traceback.print_exc()
            # Stop processing on error
            if hasattr(self, '_async_processing_timer'):
                self._async_processing_timer.stop()
            self._async_processing_state = None
    
    def _finish_async_lut_processing(self):
        """Complete the async LUT processing and display the result - NOW FULLY ASYNC"""
        try:
            if hasattr(self, '_async_processing_timer'):
                self._async_processing_timer.stop()
            
            if not hasattr(self, '_async_processing_state') or not self._async_processing_state:
                return
                
            state = self._async_processing_state
            processed_image = state['image']
            
            # Convert back to pixmap
            processed_pixmap = QPixmap.fromImage(processed_image)
            
            # REMOVED: Don't cache here - cache at the END after lines are added
            # The cache will be updated in the final step with the complete image
            
            # INSTANT FINALIZATION: Complete synchronously for maximum speed
            self.status.showMessage("Finalizing LUT...")
            
            # Store final processing state
            self._final_processing_state = {
                'pixmap': processed_pixmap,
                'processing_time': time.time() - state['start_time']
            }
            
            # Clear the main processing state 
            self._async_processing_state = None
            
            # Call finalization immediately - NO delay for instant completion
            self._async_finalize_step()
            
        except Exception as e:
            print(f"Error finishing async LUT processing: {e}")
            import traceback
            traceback.print_exc()
            # Fallback to current display
            self.status.showMessage("LUT processing completed with errors")
            self._async_processing_state = None
    
    def _async_finalize_step(self):
        """Process final LUT steps instantly - ZERO delay completion"""
        if not hasattr(self, '_final_processing_state') or not self._final_processing_state:
            return
            
        try:
            state = self._final_processing_state
            processed_pixmap = state['pixmap']
            
            # INSTANT FINALIZATION: Complete everything synchronously in one go
            self.status.showMessage("Finalizing LUT...")
            
            # Apply ALL transformations immediately: flips, then rotation,
            # in the same order as display_image
            if self.flipped_h:
                processed_pixmap = processed_pixmap.transformed(QTransform().scale(-1, 1), Qt.SmoothTransformation)
            if self.flipped_v:
                processed_pixmap = processed_pixmap.transformed(QTransform().scale(1, -1), Qt.SmoothTransformation)
            if self.rotation_angle != 0:
                transform = QTransform()
                transform.rotate(self.rotation_angle)
                processed_pixmap = processed_pixmap.transformed(transform, Qt.SmoothTransformation)

            if (self.grayscale_value != 0 or self.contrast_value != 50 or self.gamma_value != 0):
                processed_pixmap = self.apply_fast_enhancements(processed_pixmap)
            
            if (self.lines_visible and (self.has_marks())):
                processed_pixmap = self._add_lines_to_pixmap(processed_pixmap)
            
            # Scale, display and cache immediately - NO DELAYS
            final_pixmap = self._scale_pixmap(processed_pixmap, self.current_image)
            self.image_label.setPixmap(self._apply_fixed_overlays_to_pixmap(final_pixmap))
            # Reapply lines post-scale to avoid being lost by scaling
            if (self.lines_visible and (self.has_marks())) and hasattr(self, '_fast_line_update'):
                self._fast_line_update()
            
            # Update cache with complete processed image
            cache_key = self._get_lut_cache_key()
            if cache_key:
                if not hasattr(self, '_lut_process_cache'):
                    self._lut_process_cache = {}
                
                self._lut_process_cache[cache_key] = processed_pixmap.copy()
                
                # Manage cache size (keep max 3 processed images for memory)
                max_cache_size = 3
                if len(self._lut_process_cache) > max_cache_size:
                    oldest_key = next(iter(self._lut_process_cache))
                    del self._lut_process_cache[oldest_key]
            
            # Instant completion status
            processing_time = state['processing_time']
            final_msg = f"LUT applied: {self.current_lut_name} ({processing_time:.1f}s) - INSTANT completion!"
            self.status.showMessage(final_msg)
            
            # Clear finalization state immediately
            self._final_processing_state = None
                
        except Exception as e:
            print(f"Error in instant finalization: {e}")
            import traceback
            traceback.print_exc()
            self.status.showMessage("LUT finalization completed with errors")
            self._final_processing_state = None
    
    def _add_lines_to_pixmap(self, pixmap):
        """Paint every mark onto *pixmap*, an already-rotated full picture."""
        if not pixmap or pixmap.isNull():
            return pixmap
        if not (self.has_marks()):
            return pixmap
        try:
            # The shared painter keeps each mark's own size and colour, the
            # draw order, and rotation/flips. The GPU kernel that used to be
            # tried first painted everything with the live pen and knew
            # nothing of brush strokes or fills.
            if hasattr(self, 'original_pixmap') and self.original_pixmap:
                original_size = self.original_pixmap.size()
            else:
                original_size = pixmap.size()
            scale_x = pixmap.width() / original_size.width() if original_size.width() else 1.0
            scale_y = pixmap.height() / original_size.height() if original_size.height() else 1.0
            final_pixmap = pixmap.copy()
            painter = QPainter(final_pixmap)
            self._paint_marks(painter, final_pixmap.width(), final_pixmap.height(),
                              original_size, scale_x, scale_y, 0, 0)
            painter.end()
            if self._fx_layers_on() and self.current_image:
                # This path paints over the finished effects; layers that go
                # under them are put right by a full render straight after.
                QTimer.singleShot(0, lambda: self.display_image(self.current_image))
            return final_pixmap
        except Exception as e:
            print(f"Error adding lines to pixmap: {e}")
            return pixmap

    def _display_image_with_lut_preview(self, img_path):
        """Display image with smart LUT preview handling to prevent freezing"""
        # Clear all drawn lines when switching images
        self.clear_lines()

        # Animated GIF: play with QMovie instead of static pixmap
        if is_animated_image(img_path):
            self._display_animated_gif(img_path)
            return
        
        if self.current_lut and self.lut_strength > 0:
            # If LUT is active, use instant preview system
            self.current_image = img_path  # Set this first
            
            # Show instant fast preview
            self.status.showMessage(f"Loading image with {self.current_lut_name}... (instant preview)")
            QApplication.processEvents()
            
            # Create fast preview first
            self._create_fast_image_lut_preview(img_path)
            
            # Then apply full quality in background  
            QTimer.singleShot(15, lambda: self._apply_full_quality_to_current_image())
        else:
            # No LUT active, use normal fast display
            self.display_image(img_path)

    def _create_fast_image_lut_preview(self, img_path):
        """Create instant preview for new image with LUT - Enhanced GPU quality"""
        if self._studio_fx_picture_only() or self._fx_projected():
            self.display_image(img_path)                # ◧ see _studio_fx_picture_only
            return
        try:
            # Load base image quickly
            if img_path in self.pixmap_cache:
                base_pixmap = self.pixmap_cache[img_path]
            else:
                base_pixmap, error = safe_load_pixmap(img_path)
                if error:
                    self.display_image(img_path)  # Fallback to normal display
                    return
                # Cache it for future use
                self._manage_cache(self.pixmap_cache, img_path, base_pixmap)
            base_pixmap = self._studio_sheet(base_pixmap)

            # ENHANCED PREVIEW: Better quality when lines are present
            has_lines = (self.lines_visible and 
                        (self.has_marks()))
            
            if has_lines:
                # Higher quality preview when lines are present
                preview_size = min(1000, base_pixmap.width() // 1.5, base_pixmap.height() // 1.5)
                transform_quality = Qt.SmoothTransformation
            else:
                # Standard quality for no lines
                preview_size = min(600, base_pixmap.width() // 2, base_pixmap.height() // 2)
                transform_quality = Qt.FastTransformation
            
            fast_preview = base_pixmap.scaled(
                preview_size, preview_size,
                Qt.KeepAspectRatio, transform_quality
            )
            
            # Apply LUT using GPU acceleration when available
            if self.current_lut:
                lut_dict = {
                    'data': self.current_lut['data'],
                    'size': self.current_lut['size'],
                    'file_path': getattr(self.current_lut, 'file_path', 'preview')
                }
                
                # Use GPU for better quality when available - ENHANCED for lines
                if (self.gpu_processor.is_available() and 
                    fast_preview.width() * fast_preview.height() > 100000) or \
                   (has_lines and self.gpu_processor.is_available() and 
                    fast_preview.width() * fast_preview.height() > 30000):
                    
                    # Very aggressive GPU usage when lines are present
                    print(f"Using GPU for fast image LUT preview ({fast_preview.width()}x{fast_preview.height()}, lines: {has_lines})")
                    
                    # Convert pixmap to image for GPU processing
                    preview_image = fast_preview.toImage()
                    if preview_image.format() != preview_image.Format.Format_RGB32:
                        preview_image = preview_image.convertToFormat(preview_image.Format.Format_RGB32)
                    
                    # Apply LUT using GPU
                    gpu_result = self.gpu_processor.apply_lut_gpu(
                        preview_image, 
                        lut_dict['data'], 
                        lut_dict['size'], 
                        self.lut_strength / 100.0
                    )
                    
                    if gpu_result is not None:
                        fast_preview = QPixmap.fromImage(gpu_result)
                    else:
                        # Fallback to CPU if GPU fails
                        print("GPU image preview failed, falling back to CPU")
                        fast_preview = self.apply_lut_to_image(fast_preview, lut_dict, self.lut_strength)
                else:
                    # Use CPU LUT processing for smaller previews
                    fast_preview = self.apply_lut_to_image(fast_preview, lut_dict, self.lut_strength)
            
            # Apply basic transformations (rotation, flips)
            fast_preview = self._apply_quick_transforms(fast_preview, transform_quality)
            
            # Scale to display size and show immediately
            final_preview = self._scale_pixmap(fast_preview, img_path)
            self.image_label.setPixmap(final_preview)
            QApplication.processEvents()
            
        except Exception as e:
            print(f"Error creating fast image preview: {e}")
            import traceback
            traceback.print_exc()
            # Fallback to normal display
            self.display_image(img_path)

    def _apply_quick_transforms(self, pixmap, quality=Qt.FastTransformation):
        """Apply flips, then rotation, with the given quality for a preview.

        Flip first, like display_image. On a 90/270 picture the other order
        mirrors it along the wrong axis, so the marks (placed for the
        display_image order) no longer sat on what they were drawn over.
        """
        if not pixmap or pixmap.isNull():
            return pixmap
        if self.flipped_h:
            pixmap = pixmap.transformed(QTransform().scale(-1, 1), quality)
        if self.flipped_v:
            pixmap = pixmap.transformed(QTransform().scale(1, -1), quality)
        if self.rotation_angle != 0:
            transform = QTransform()
            transform.rotate(self.rotation_angle)
            pixmap = pixmap.transformed(transform, quality)
        return pixmap

    def _apply_full_quality_to_current_image(self):
        """Apply full quality processing to the current image"""
        if self.current_image:
            self.display_image(self.current_image)

    def _apply_ultra_fast_lut(self, pixmap):
        """Ultra-fast LUT application for instant preview (sacrifices quality for speed)"""
        if not self.current_lut or not pixmap or pixmap.isNull():
            return pixmap
            
        try:
            image = pixmap.toImage()
            if image.isNull():
                return pixmap
                
            # Convert to fast format
            if image.format() != image.Format.Format_RGB32:
                image = image.convertToFormat(image.Format.Format_RGB32)
            
            width = image.width()
            height = image.height()
            lut_data = self.current_lut['data']
            lut_size = self.current_lut['size']
            strength_factor = self.lut_strength / 100.0
            
            # Ultra-fast processing: sample every 2nd pixel for better quality preview
            sample_rate = 2  # Reduced from 4 to 2 for better quality
            
            for y in range(0, height, sample_rate):
                scan_line = image.scanLine(y)
                
                for x in range(0, width, sample_rate):
                    offset = x * 4
                    
                    # Read pixel
                    b = scan_line[offset]
                    g = scan_line[offset + 1]
                    r = scan_line[offset + 2]
                    a = scan_line[offset + 3]
                    
                    # Normalize and apply nearest-neighbor LUT lookup
                    r_norm = r / 255.0
                    g_norm = g / 255.0
                    b_norm = b / 255.0
                    
                    # Fast nearest-neighbor lookup
                    lut_result = self._nearest_neighbor_lut(r_norm, g_norm, b_norm, lut_data, lut_size)
                    
                    # Blend and write back
                    final_r = int((r_norm * (1.0 - strength_factor) + lut_result[0] * strength_factor) * 255)
                    final_g = int((g_norm * (1.0 - strength_factor) + lut_result[1] * strength_factor) * 255)
                    final_b = int((b_norm * (1.0 - strength_factor) + lut_result[2] * strength_factor) * 255)
                    
                    # Clamp values
                    final_r = max(0, min(255, final_r))
                    final_g = max(0, min(255, final_g))
                    final_b = max(0, min(255, final_b))
                    
                    # Write to current pixel
                    scan_line[offset] = final_b
                    scan_line[offset + 1] = final_g
                    scan_line[offset + 2] = final_r
                    scan_line[offset + 3] = a
                    
                    # Fill adjacent pixel for smoother result (only horizontally)
                    if x + 1 < width:
                        next_offset = (x + 1) * 4
                        scan_line[next_offset] = final_b
                        scan_line[next_offset + 1] = final_g
                        scan_line[next_offset + 2] = final_r
                        scan_line[next_offset + 3] = scan_line[next_offset + 3]
                
                # Fill the next row with same data for smoother preview
                if y + 1 < height:
                    next_line = image.scanLine(y + 1)
                    # Copy current line to next line for smoother blocks
                    for x in range(0, width, sample_rate):
                        if x < width:
                            src_offset = x * 4
                            # Only copy processed pixels
                            next_line[src_offset] = scan_line[src_offset]
                            next_line[src_offset + 1] = scan_line[src_offset + 1]
                            next_line[src_offset + 2] = scan_line[src_offset + 2]
                            next_line[src_offset + 3] = scan_line[src_offset + 3]
                            
                            # Also copy the adjacent pixel if it exists
                            if x + 1 < width:
                                next_src_offset = (x + 1) * 4
                                next_line[next_src_offset] = scan_line[next_src_offset]
                                next_line[next_src_offset + 1] = scan_line[next_src_offset + 1]
                                next_line[next_src_offset + 2] = scan_line[next_src_offset + 2]
                                next_line[next_src_offset + 3] = scan_line[next_src_offset + 3]
            
            return QPixmap.fromImage(image)
            
        except Exception as e:
            print(f"Error in ultra-fast LUT: {e}")
            return pixmap

    def _nearest_neighbor_lut(self, r, g, b, lut_data, lut_size):
        """Fastest possible LUT lookup - pure nearest neighbor"""
        try:
            # Scale to LUT coordinates
            r_idx = max(0, min(lut_size - 1, int(r * (lut_size - 1) + 0.5)))
            g_idx = max(0, min(lut_size - 1, int(g * (lut_size - 1) + 0.5)))
            b_idx = max(0, min(lut_size - 1, int(b * (lut_size - 1) + 0.5)))
            
            # Direct lookup - no interpolation
            index = r_idx + g_idx * lut_size + b_idx * lut_size * lut_size
            if 0 <= index < len(lut_data):
                return lut_data[index]
            else:
                return (r, g, b)
        except:
            return (r, g, b)

    def _apply_basic_enhancements(self, pixmap):
        """Apply basic enhancements quickly for preview"""
        if not pixmap or pixmap.isNull():
            return pixmap
            
        # For fast preview, skip complex enhancements
        # Just return the LUT-processed pixmap
        return pixmap

    def update_lut_strength(self, value):
        """Update LUT application strength using unified processing pipeline"""
        self.lut_strength = value
        
        # Clear caches for immediate update (including LUT process cache)
        self.enhancement_cache.clear()
        self.scaled_cache.clear()
        if hasattr(self, '_lut_process_cache'):
            self._lut_process_cache.clear()  # Clear LUT cache when strength changes
        
        # CRITICAL: Clear zoom optimization cache when LUT strength changes
        if hasattr(self, '_last_processed_image'):
            self._last_processed_image = None
        self._last_processed_has_lut = False
        
        # Use the same processing path as display_image for consistency
        if self.current_image:
            self.display_image(self.current_image)
            if self.lut_enabled and self.current_lut and value > 0:
                lut_name = self.current_lut_name if self.current_lut_name != "None" else "LUT"
                self.status.showMessage(f"{lut_name} strength: {value}%")
            elif value == 0:
                self.status.showMessage("LUT disabled (strength: 0%)")
            else:
                self.status.showMessage(f"LUT strength: {value}% (no LUT selected)")
    
    def _get_lut_cache_key(self):
        """Generate cache key for LUT processing - includes lines and enhancements"""
        if not self.lut_enabled or not self.current_lut or not self.current_image:
            return None
            
        # Create comprehensive cache key including all visual modifications
        lut_file_path = getattr(self.current_lut, 'file_path', 'unknown')
        
        # Include line information in cache key
        lines_key = ""
        if self.lines_visible and (self.has_marks()):
            # Create a compact representation of all lines
            vlines = f"v{len(self.drawn_lines)}" if self.drawn_lines else ""
            hlines = f"h{len(self.drawn_horizontal_lines)}" if self.drawn_horizontal_lines else ""
            flines = f"f{len(self.drawn_free_lines)}" if self.drawn_free_lines else ""
            strokes = f"s{len(self.drawn_free_strokes)}" if self.drawn_free_strokes else ""
            # Fills are marks too; without them a LUT composite with the old
            # set of marks baked in would be reused after a new fill.
            strokes += f"F{len(self.drawn_fills)}" if self.drawn_fills else ""
            color_key = self.line_color.name()
            thickness_key = str(self.line_thickness)
            lines_key = f"_lines_{vlines}{hlines}{flines}{strokes}_{color_key}_{thickness_key}_{self._layers_signature()}"
        
        # Include enhancement settings in cache key
        enhancements_key = ""
        if (self.grayscale_value != 0 or self.contrast_value != 50 or self.gamma_value != 0):
            enhancements_key = f"_enh_{self.grayscale_value}_{self.contrast_value}_{self.gamma_value}"
        
        return f"{self.current_image}_{lut_file_path}_{self.lut_strength}{lines_key}{enhancements_key}"
    
    def _apply_cached_transforms(self, pixmap):
        """Apply flips, then rotation, to a cached pixmap (as display_image does)."""
        if not pixmap or pixmap.isNull():
            return pixmap
        if self.flipped_h:
            pixmap = pixmap.transformed(QTransform().scale(-1, 1), Qt.SmoothTransformation)
        if self.flipped_v:
            pixmap = pixmap.transformed(QTransform().scale(1, -1), Qt.SmoothTransformation)
        if self.rotation_angle != 0:
            transform = QTransform()
            transform.rotate(self.rotation_angle)
            pixmap = pixmap.transformed(transform, Qt.SmoothTransformation)
        return pixmap
