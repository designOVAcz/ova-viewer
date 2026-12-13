Canvas textures for the 🧵 canvas (drawing/weave.py)

Made from photo-scanned fabrics by ambientCG (https://ambientcg.com), licensed
CC0 1.0 Universal (public domain) - free to use, change and ship, no
attribution required (credited here anyway).

  linen      Fabric039   fine linen
  raw_linen  Fabric036   raw, slubby linen
  canvas     Fabric030   cotton canvas
  rough      Fabric040   rough, open canvas

Papers, made rather than photographed (paper tooth is random grain, which
periodic noise shaped in the frequency domain gives truly - a weave it does
not): white noise band-passed to each paper's grain, pitted (flat tops with
hollows), then lit from the top left like the scanned maps. Made by
make_papers.py (in the development scratchpad; the recipe is in weave.py's
comment), the same files for the Android app's assets.

  hot_pressed   a very fine, even grain, nearly smooth
  cold_pressed  the classic watercolour paper: medium dimples, fine grain in them
  rough_paper   deep, large hollows, a coarse open surface
  handmade      fibres lying every way, lumps between them (a mould-made sheet)

Each as two seamless greyscale maps:
  *_relief.jpg  2048 px  light and shade: the photo's brightness and its normal
                         map lit from the top left, high-passed (sigma 20 px,
                         wrapped) so the tile has no blotches
  *_height.jpg  1024 px  the displacement map, high-passed, stretched to 1..99 %:
                         where the threads stand up (the tooth)
