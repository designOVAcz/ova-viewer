package com.ovaviewer.app.data

import android.provider.DocumentsContract

/**
 * Human ("natural") order: runs of digits compare as numbers, so page 2 comes before
 * page 10 ("1, 2, 3 … 9, 10, 11", not "1, 10, 11, 2"); letters compare ignoring case.
 * Leading zeros don't change a number's place (007 = 7); on a tie, the one written
 * shorter comes first, so the order is stable.
 */
object NaturalOrder : Comparator<String> {
    override fun compare(a: String, b: String): Int {
        var i = 0
        var j = 0
        while (i < a.length && j < b.length) {
            val ca = a[i]
            val cb = b[j]
            if (ca.isDigit() && cb.isDigit()) {
                val si = i; val sj = j
                while (i < a.length && a[i].isDigit()) i++
                while (j < b.length && b[j].isDigit()) j++
                val na = a.substring(si, i).trimStart('0')
                val nb = b.substring(sj, j).trimStart('0')
                // longer number (without leading zeros) is bigger; same length: digit by digit
                if (na.length != nb.length) return na.length - nb.length
                val c = na.compareTo(nb)
                if (c != 0) return c
            } else {
                val c = ca.lowercaseChar().compareTo(cb.lowercaseChar())
                if (c != 0) return c
                i++; j++
            }
        }
        val rest = (a.length - i) - (b.length - j)
        return if (rest != 0) rest else a.length - b.length
    }

    /**
     * What a file sorts by: its path inside the picked folder ("Book/chapter 2/page 10.jpg"),
     * so a book split into folders reads in order; just its name when there is no path.
     */
    fun keyOf(item: MediaItem): String =
        runCatching { DocumentsContract.getDocumentId(item.uri).substringAfter(':') }
            .getOrNull()?.takeIf { it.isNotEmpty() } ?: item.name
}
