// acl_dump: decode an ACL v1.2.x compressed clip (UE4 ACL plugin) -> raw float dump
#include <cstdio>
#include <cstdlib>
#include <vector>
#include <cstring>
#include "acl/core/ansi_allocator.h"
#include "acl/core/compressed_clip.h"
#include "acl/algorithm/uniformly_sampled/decoder.h"
using namespace acl::uniformly_sampled;
using namespace acl;
struct Writer : OutputWriter {
    std::vector<float>* out; uint16_t nb;
    void write_bone_rotation(uint16_t b, const Quat_32& q){ float* p=&(*out)[b*10]; p[0]=quat_get_x(q);p[1]=quat_get_y(q);p[2]=quat_get_z(q);p[3]=quat_get_w(q);}
    void write_bone_translation(uint16_t b, const Vector4_32& t){ float* p=&(*out)[b*10+4]; p[0]=vector_get_x(t);p[1]=vector_get_y(t);p[2]=vector_get_z(t);}
    void write_bone_scale(uint16_t b, const Vector4_32& s){ float* p=&(*out)[b*10+7]; p[0]=vector_get_x(s);p[1]=vector_get_y(s);p[2]=vector_get_z(s);}
};
int main(int argc,char**argv){
    if(argc<3){fprintf(stderr,"usage: acl_dump in.acl out.bin\n");return 2;}
    FILE*f=fopen(argv[1],"rb"); if(!f){perror("open");return 2;}
    fseek(f,0,SEEK_END); long n=ftell(f); fseek(f,0,SEEK_SET);
    ANSIAllocator alloc;
    void* buf=alloc.allocate((size_t)n,16); if(fread(buf,1,n,f)!=(size_t)n){return 2;} fclose(f);
    const CompressedClip* clip=static_cast<const CompressedClip*>(buf);
    ErrorResult r=clip->is_valid(true);
    if(r.any()){fprintf(stderr,"INVALID: %s\n",r.c_str());return 3;}
    const ClipHeader& H=get_clip_header(*clip); uint16_t nb=H.num_bones; uint32_t ns=H.num_samples; float rate=H.sample_rate;
    printf("valid ok | bones=%u samples=%u rate=%.4f size=%u algo=%d rotfmt=%d transfmt=%d scalefmt=%d\n",nb,ns,rate,clip->get_size(),(int)clip->get_algorithm_type(),(int)H.rotation_format,(int)H.translation_format,(int)H.scale_format);
    DecompressionContext<DefaultDecompressionSettings> ctx; ctx.initialize(*clip);
    FILE*o=fopen(argv[2],"wb"); uint32_t hdr[2]={nb,ns}; fwrite(hdr,4,2,o); fwrite(&rate,4,1,o);
    std::vector<float> pose(nb*10); Writer w; w.out=&pose; w.nb=nb;
    for(uint32_t i=0;i<ns;i++){ ctx.seek(ns>1? (float)i/rate:0.f, SampleRoundingPolicy::None); ctx.decompress_pose(w); fwrite(pose.data(),4,pose.size(),o);}
    fclose(o); return 0;
}
