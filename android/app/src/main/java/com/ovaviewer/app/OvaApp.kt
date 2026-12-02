package com.ovaviewer.app

import android.app.Application
import coil3.ImageLoader
import coil3.PlatformContext
import coil3.SingletonImageLoader
import coil3.gif.AnimatedImageDecoder
import coil3.video.VideoFrameDecoder
import com.ovaviewer.app.data.PdfPageFetcher
import com.ovaviewer.app.data.PdfPageKeyer

class OvaApp : Application(), SingletonImageLoader.Factory {
    override fun newImageLoader(context: PlatformContext): ImageLoader =
        ImageLoader.Builder(context)
            .components {
                add(AnimatedImageDecoder.Factory()) // animated GIF / WebP
                add(VideoFrameDecoder.Factory())    // a frame of a video, for thumbnails
                add(PdfPageFetcher.Factory())       // PDF pages
                add(PdfPageKeyer())
            }
            .build()
}
