"""Makes cheddar/print.ttf and print-bold.ttf: DejaVu Sans with only the letters that a PDF of Cheddar's needs. Run it once, on any computer.

    pip install fonttools
    python tools/make_print_font.py folder/with/DejaVuSans.ttf/and/DejaVuSans-Bold.ttf
"""

import sys
from pathlib import Path

from fontTools import subset

# Latin, Greek with all accents, the common Cyrillic letters, quotes, dashes, arrows and the euro
LETTERS = ("U+0020-007E,U+00A0-017F,U+0192,U+0218-021B,U+0370-03FF,U+0400-045F,U+0490-0491,U+1F00-1FFF,U+2010-2027,U+2030,U+2032-2033,U+2039-203A,"
           "U+2044,U+20AC,U+2116,U+2122,U+2190-2193,U+2212,U+2248,U+2260,U+2264-2265,U+FFFD")
HERE = Path(__file__).parent.parent / "cheddar"

for name, ours in (("DejaVuSans.ttf", "print.ttf"), ("DejaVuSans-Bold.ttf", "print-bold.ttf")):
    subset.main([str(Path(sys.argv[1]) / name), f"--unicodes={LETTERS}", "--no-hinting", "--layout-features=", "--notdef-outline", "--name-IDs=0,1,2,4,5,6,13,14",
                 "--drop-tables+=GDEF,GPOS,GSUB,kern,gasp,FFTM,MATH", f"--output-file={HERE / ours}"])
