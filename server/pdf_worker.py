"""One PDF per worker. A broken native renderer cannot take down the notebook."""
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / ".deps"), str(ROOT)]


def render(folder, limit):
    import pypdfium2 as pdfium
    from server.media import jpeg
    with pdfium.PdfDocument(folder / 'original.pdf') as doc:
        if len(doc) > limit:
            return 2
        if len(doc) < 1:
            return 1
        for n in range(len(doc)):
            page = doc[n]
            try:
                width, height = page.get_size()
                if not all(math.isfinite(v) and v > 0 for v in (width, height)):
                    return 1
                bmp = page.render(scale=min(3.0, 3000 / max(width, height)))
                try:
                    (folder / f"{n+1}.jpg").write_bytes(jpeg(bmp.to_pil()))
                finally:
                    bmp.close()
            finally:
                page.close()
    return 0


if __name__ == '__main__':
    try:
        code = render(Path(sys.argv[1]), int(sys.argv[2]))
    except Exception:
        code = 1
    sys.exit(code)
