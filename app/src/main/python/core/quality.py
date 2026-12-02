# -*- coding: utf-8 -*-
"""core/quality.py - texture export quality -> kaunsa mip.  Pure function, settings file nahi padhta."""


def pick_mip(mips, quality="highest"):
    """mips: [(width, height, has_data), ...] bade se chhota. Return mip index ya None.

      highest : file me jo sabse bada mip maujood hai (data wala)
      medium  : usse 1 level chhota (aadha width/height)
      low     : usse 2 level chhota (chautha hissa)
    Data na ho wale mips (jaise .ubulk missing) chhod diye jate hain. Level kam pade to sabse chhota available."""
    avail = [i for i, (_w, _h, ok) in enumerate(mips) if ok]
    if not avail:
        return None
    step = {"highest": 0, "medium": 1, "low": 2}.get(quality)
    if step is None:
        raise ValueError("quality highest/medium/low me se ho: %r" % (quality,))
    return avail[min(step, len(avail) - 1)]
