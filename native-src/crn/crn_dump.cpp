// crn_dump.cpp - Unity-fork crunch (CRN) -> raw block data of every mip.   usage: crn_dump in.crn out.raw   (prints: format w h levels bytes_per_block)
#include <cstdio>
#include <cstring>
#include <cstdint>
#include <cstdlib>
#include <vector>
#include "crn_decomp.h"
int main(int argc, char** argv) {
  if (argc < 3) { fprintf(stderr, "usage: crn_dump in out\n"); return 2; }
  FILE* f = fopen(argv[1], "rb"); if (!f) return 3; fseek(f, 0, SEEK_END); long n = ftell(f); fseek(f, 0, SEEK_SET);
  std::vector<unsigned char> d(n); if (fread(d.data(), 1, n, f) != (size_t)n) return 3; fclose(f);
  crnd::crn_texture_info ti; ti.m_struct_size = sizeof(ti);
  if (!crnd::crnd_get_texture_info(d.data(), (crn_uint32)n, &ti)) { fprintf(stderr, "get_texture_info failed\n"); return 4; }
  crn_uint32 bpb = crnd::crnd_get_bytes_per_dxt_block(ti.m_format);
  crnd::crnd_unpack_context ctx = crnd::crnd_unpack_begin(d.data(), (crn_uint32)n); if (!ctx) { fprintf(stderr, "unpack_begin failed\n"); return 5; }
  FILE* o = fopen(argv[2], "wb"); printf("%d %d %d %d %d\n", (int)ti.m_format, (int)ti.m_width, (int)ti.m_height, (int)ti.m_levels, (int)bpb);
  for (crn_uint32 l = 0; l < ti.m_levels; l++) {
    crn_uint32 w = ti.m_width >> l; if (!w) w = 1; crn_uint32 h = ti.m_height >> l; if (!h) h = 1;
    crn_uint32 bw = (w + 3) / 4, bh = (h + 3) / 4, pitch = bw * bpb, sz = pitch * bh; std::vector<unsigned char> b(sz);
    void* dst[1] = { b.data() };
    if (!crnd::crnd_unpack_level(ctx, dst, sz, pitch, l)) { fprintf(stderr, "unpack_level %d failed\n", l); return 6; }
    fwrite(b.data(), 1, sz, o);
  }
  fclose(o); crnd::crnd_unpack_end(ctx); return 0;
}
