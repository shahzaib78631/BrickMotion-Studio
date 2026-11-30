#include "bmr/world_gi.h"

#include <algorithm>
#include <atomic>
#include <array>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <limits>
#include <thread>
#include <unordered_map>
#include <utility>
#include <vector>

namespace bmr {
namespace {

using V = WorldGiVec3;
V add(V a, V b) { return {a.x+b.x, a.y+b.y, a.z+b.z}; }
V sub(V a, V b) { return {a.x-b.x, a.y-b.y, a.z-b.z}; }
V mul(V a, float k) { return {a.x*k, a.y*k, a.z*k}; }
V times(V a, V b) { return {a.x*b.x, a.y*b.y, a.z*b.z}; }
float dot3(V a, V b) { return a.x*b.x + a.y*b.y + a.z*b.z; }
float length3(V a) { return std::sqrt(std::max(dot3(a,a), 0.0f)); }
V unit(V a) { return mul(a, 1.0f/std::max(length3(a), 1e-8f)); }
float max3(V v) { return std::max({v.x,v.y,v.z}); }
float clamp01(float x) { return std::clamp(x, 0.f, 1.f); }
/// Runs `work(z0, z1)` over slabs of the grid's z. Each slab writes only its own texels and takes
/// the sources in the same order, so the volume is bit-identical however many threads share it.
template <class Work>
void slabs(uint32_t nz, uint32_t threads, const Work& work) {
  if (!threads) threads=std::max(1u,std::thread::hardware_concurrency());
  // More slabs than threads: the model is rarely spread evenly along z.
  std::atomic<uint32_t> next{0};
  const auto run=[&] { for (uint32_t z; (z=next.fetch_add(1))<nz;) work(int(z),int(z)); };
  std::vector<std::thread> pool;
  for (uint32_t i=1;i<std::min(threads,nz);++i) pool.emplace_back(run);
  run();
  for (auto& t : pool) t.join();
}
/// The same for a list: `work(i)` writes only item i.
template <class Work>
void shared(size_t count, uint32_t threads, const Work& work) {
  constexpr size_t chunk=256;
  slabs(uint32_t((count+chunk-1)/chunk),threads,[&](int c,int) {
    for (size_t i=size_t(c)*chunk,end=std::min(count,i+chunk);i<end;++i) work(i);
  });
}
constexpr float pi = 3.14159265358979323846f;
constexpr V axes[6] = {{1,0,0},{-1,0,0},{0,1,0},{0,-1,0},{0,0,1},{0,0,-1}};

struct Accum {
  V p{}, n{}, a{};
  double area = 0;
  double emissionArea = 0;
};
struct Source { V p{}, n{}, albedo{}, radiance{}; float area=0, emission=0; int x=0,y=0,z=0; uint64_t key=0; };

size_t voxel(const WorldGiVolume& v, int x, int y, int z) {
  return (static_cast<size_t>(z)*v.ny + static_cast<size_t>(y))*v.nx + static_cast<size_t>(x);
}
int cell(float world, float origin, float step, int maxCell) {
  return std::clamp(static_cast<int>(std::floor((world-origin)/step+0.5f)), 0, maxCell-1);
}
V texel(const WorldGiVolume& v, int x, int y, int z) {
  return {v.origin.x + x*v.step, v.origin.y+y*v.step, v.origin.z+z*v.step};
}
int face(V n) {
  const float x=std::abs(n.x), y=std::abs(n.y), z=std::abs(n.z);
  return x>=y && x>=z ? (n.x>=0 ? 0 : 1) : y>=z ? (n.y>=0 ? 2 : 3) : (n.z>=0 ? 4 : 5);
}

// Conservative voxel visibility between two patches. This is a coarse geometry
// test during CACHE BAKING, not a ray traced query for every shaded pixel.
// The endpoint cells are ignored so closely facing LEGO faces can exchange light.
//
// `from` is always a texel centre, so the walk is done in cells: no division or floor per step.
bool unblocked(const uint8_t* occupied, const WorldGiVolume& v, V toCell, float distance,
               int ax, int ay, int az, int bx, int by, int bz) {
  const int steps=std::min(28, static_cast<int>(std::ceil(distance/v.step*2.0f)));
  if (steps<=2) return true;
  const unsigned nx=v.nx, ny=v.ny, nz=v.nz;
  const auto down=[](float f) { const int i=int(f); return i-(f<float(i)); };  // floor
  const float each=1.0f/float(steps);
  const V d={(toCell.x-float(ax))*each,(toCell.y-float(ay))*each,(toCell.z-float(az))*each};
  const V start={float(ax)+0.5f,float(ay)+0.5f,float(az)+0.5f};
  for (int i=1; i<steps; ++i) {
    const int x=down(start.x+d.x*float(i)), y=down(start.y+d.y*float(i)), z=down(start.z+d.z*float(i));
    // A texel outside the grid has empty cells around it.
    if (unsigned(x)>=nx || unsigned(y)>=ny || unsigned(z)>=nz) continue;
    if (!occupied[voxel(v,x,y,z)]) continue;
    if ((x==ax && y==ay && z==az) || (x==bx && y==by && z==bz)) continue;
    return false;
  }
  return true;
}

// Approximate the part of a large studio source covered by nearby LEGO geometry.
// This is a handful of occupancy lookups per surfel *at cache build time*, not
// ray tracing or shadow sampling during viewport rendering. The disks are wide,
// so blocked central directions retain a soft penumbra instead of going black.
float studioVisibility(const WorldGiVolume& v, const std::vector<uint8_t>& occupied,
                       const Source& source, V toward) {
  const V start=add(source.p,mul(source.n,0.4f*v.step));
  for (int k=1;k<=10;++k) {
    const V p=add(start,mul(toward,k*0.7f*v.step));
    const float gx=(p.x-v.origin.x)/v.step, gy=(p.y-v.origin.y)/v.step, gz=(p.z-v.origin.z)/v.step;
    if (gx<0 || gy<0 || gz<0 || gx>=v.nx || gy>=v.ny || gz>=v.nz) break;
    const int x=cell(p.x,v.origin.x,v.step,int(v.nx));
    const int y=cell(p.y,v.origin.y,v.step,int(v.ny));
    const int z=cell(p.z,v.origin.z,v.step,int(v.nz));
    if (x==source.x && y==source.y && z==source.z) continue;
    if (occupied[voxel(v,x,y,z)]) return 0.30f;
  }
  return 1.0f;
}

// Deterministic short-range ray tests are executed only while BAKING the CPU
// cache, never by the Metal viewport shader. This is intentionally a coarse
// occupancy approximation of Studio's 45-degree emitter disks, not triangle RT.
// Skip the origin voxel so a point at a brick boundary does not shadow itself.
//
// Probes sit on cell centres, so a direction visits the same cell offsets from every probe: they
// are worked out once per direction.
struct ProbeStep { int x, y, z; ptrdiff_t at; };
using ProbeRay = std::vector<ProbeStep>;
ProbeRay probeRay(const WorldGiVolume& v, V dir, int maxSteps) {
  ProbeRay ray;
  for (int k=0; k<maxSteps; ++k) {
    const float reach=1.05f+float(k)*0.85f;
    const int x=int(std::floor(dir.x*reach+0.5f)), y=int(std::floor(dir.y*reach+0.5f)),
              z=int(std::floor(dir.z*reach+0.5f));
    ray.push_back({x,y,z,(ptrdiff_t(z)*ptrdiff_t(v.ny)+y)*ptrdiff_t(v.nx)+x});
  }
  return ray;
}
bool probeRayOpen(const uint8_t* at, const WorldGiVolume& v, const ProbeRay& ray, int px, int py, int pz) {
  for (const ProbeStep& s : ray) {
    // An unsigned compare also catches cells below zero.
    if (unsigned(px+s.x)>=v.nx || unsigned(py+s.y)>=v.ny || unsigned(pz+s.z)>=v.nz)
      return true;  // outside the model's volume: visible studio/environment
    if (at[s.at]) return false;
  }
  return true;
}

std::array<V,5> diskDirections(V main, float rim) {
  const V n=unit(main);
  const V helper=std::abs(n.y)<0.85f ? V{0,1,0} : V{1,0,0};
  const V t=unit({n.y*helper.z-n.z*helper.y,
                  n.z*helper.x-n.x*helper.z,n.x*helper.y-n.y*helper.x});
  const V b={n.y*t.z-n.z*t.y,n.z*t.x-n.x*t.z,n.x*t.y-n.y*t.x};
  const float forward=std::sqrt(1.0f-rim*rim);
  return {n,unit(add(mul(n,forward),mul(t,rim))),
            unit(sub(mul(n,forward),mul(t,rim))),
            unit(add(mul(n,forward),mul(b,rim))),
            unit(sub(mul(n,forward),mul(b,rim)))};
}

void bakeStudioOcclusion(WorldGiVolume& v, const std::vector<uint8_t>& occupied,
                         const std::array<WorldGiLight,4>& lights, bool enabled, uint32_t threads) {
  for (auto& a:v.sky) a.assign(v.count(),1.f);
  v.studio.assign(v.count()*4,1.f);
  if (!enabled) return;
  // Only probes within two voxels of an actual surface can ever be sampled by
  // the plastic fragment. Leave distant empty space at full visibility. This
  // substantially reduces bake time on models with long, thin rotor blades.
  std::vector<uint8_t> relevant(v.count(),0);
  for (uint32_t z=0;z<v.nz;++z) for (uint32_t y=0;y<v.ny;++y) for (uint32_t x=0;x<v.nx;++x) {
    if (!occupied[voxel(v,int(x),int(y),int(z))]) continue;
    for (int dz=-2;dz<=2;++dz)for(int dy=-2;dy<=2;++dy)for(int dx=-2;dx<=2;++dx){
      const int nx=int(x)+dx,ny=int(y)+dy,nz=int(z)+dz;
      if(nx>=0 && ny>=0 && nz>=0 && nx<int(v.nx) && ny<int(v.ny) && nz<int(v.nz))
        relevant[voxel(v,nx,ny,nz)]=1;
    }
  }
  const int maxDistance=std::min(28,int(std::max({v.nx,v.ny,v.nz})));
  const auto rays=[&](V toward,float rim) {
    std::array<ProbeRay,5> out;
    const auto dirs=diskDirections(toward,rim);
    for (int i=0;i<5;++i) out[i]=probeRay(v,dirs[i],maxDistance);
    return out;
  };
  std::array<std::array<ProbeRay,5>,6> skyDirs;
  for (int i=0;i<6;++i) skyDirs[i]=rays(axes[i],0.80f);
  std::array<std::array<ProbeRay,5>,4> lightDirs;
  for (int i=0;i<4;++i) if (lights[i].strength>0)
    lightDirs[i]=rays(lights[i].toward,0.56f);
  // Precompute 4 soft-disk visibilities and six oriented sky visibilities per
  // probe. No per-fragment rays, no MSAA texture or temporal-frame dependency.
  slabs(v.nz,threads,[&](int z0,int z1) {
  for (int z=z0; z<=z1; ++z) for (uint32_t y=0; y<v.ny; ++y) for (uint32_t x=0; x<v.nx; ++x) {
    const size_t at=voxel(v,int(x),int(y),int(z));
    if (!relevant[at]) continue;
    const uint8_t* here=occupied.data()+at;
    for (int li=0; li<4; ++li) {
      if (lights[li].strength<=0) continue;
      int visible=0;
      for (const ProbeRay& ray:lightDirs[li]) visible+=probeRayOpen(here,v,ray,int(x),int(y),z) ? 1:0;
      v.studio[4*at+li]=float(visible)*0.2f;
    }
    for (int axis=0; axis<6; ++axis) {
      int visible=0;
      for (const ProbeRay& ray:skyDirs[axis]) visible+=probeRayOpen(here,v,ray,int(x),int(y),z) ? 1:0;
      v.sky[axis][at]=float(visible)*0.2f;
    }
  }
  });
}

float sampleScalar(const WorldGiVolume& v, const std::vector<float>& values, V p, int offset, int stride) {
  const V f=mul(sub(p,v.origin),1.0f/v.step);
  const float xx=std::clamp(f.x,0.0f,float(v.nx-1)), yy=std::clamp(f.y,0.0f,float(v.ny-1)), zz=std::clamp(f.z,0.0f,float(v.nz-1));
  const int x=int(xx), y=int(yy), z=int(zz);
  const int x1=std::min(x+1,int(v.nx-1)), y1=std::min(y+1,int(v.ny-1)), z1=std::min(z+1,int(v.nz-1));
  float sum=0;
  for (int i=0;i<8;++i) {
    const int ix=i&1 ? x1:x, iy=i&2 ? y1:y, iz=i&4 ? z1:z;
    const float w=(i&1 ? xx-x:1-(xx-x))*(i&2 ? yy-y:1-(yy-y))*(i&4 ? zz-z:1-(zz-z));
    sum+=values[voxel(v,ix,iy,iz)*stride+offset]*w;
  }
  return sum;
}

V readTrilinear(const WorldGiVolume& v, int axis, V p) {
  if (v.empty()) return {};
  const V f=mul(sub(p,v.origin),1.0f/v.step);
  const float xx=std::clamp(f.x,0.0f,float(v.nx-1)), yy=std::clamp(f.y,0.0f,float(v.ny-1)), zz=std::clamp(f.z,0.0f,float(v.nz-1));
  const int x=int(xx), y=int(yy), z=int(zz);
  const int x1=std::min(x+1,int(v.nx-1)), y1=std::min(y+1,int(v.ny-1)), z1=std::min(z+1,int(v.nz-1));
  V sum{};
  for (int i=0;i<8;++i) {
    const int ix=i&1 ? x1:x, iy=i&2 ? y1:y, iz=i&4 ? z1:z;
    const float w=(i&1 ? xx-x:1-(xx-x))*(i&2 ? yy-y:1-(yy-y))*(i&4 ? zz-z:1-(zz-z));
    const size_t k=voxel(v,ix,iy,iz)*3;
    sum=add(sum,mul({v.rgb[axis][k],v.rgb[axis][k+1],v.rgb[axis][k+2]},w));
  }
  return sum;
}

/// One source's light arriving at one texel: what both bounces share. Only the radiance differs.
struct Transfer { float axis[3]; int8_t dx, dy; uint8_t sign; };
/// All of a source's, by the texel's z: `at[dz+radius]` is where that slab's begin.
struct SourcePaths {
  std::vector<Transfer> to;
  std::vector<uint32_t> at;
};

/// Texels are counted from the source, and those outside the grid are kept, so that the paths hold
/// for any grid of the same lattice.
SourcePaths pathsFrom(const WorldGiVolume& v, const Source& s, const std::vector<uint8_t>& occupied,
                      bool checkVisibility, float influence) {
  SourcePaths out;
  const float reach = v.step * influence;
  const int radius=int(std::ceil(influence));
  out.at.assign(2*radius+2,0);
  const V toCell=mul(sub(s.p,v.origin),1.0f/v.step);
  if (s.area>0) for (int dz=-radius;dz<=radius;++dz) {
    out.at[dz+radius]=uint32_t(out.to.size());
    for (int dy=-radius;dy<=radius;++dy) for (int dx=-radius;dx<=radius;++dx) {
      if (!dx && !dy && !dz) continue;  // avoid self-illumination
      const int x=s.x+dx, y=s.y+dy, z=s.z+dz;
      const V toward=sub(s.p,texel(v,x,y,z));
      const float d2=dot3(toward,toward);
      if (d2<0.16f*v.step*v.step || d2>reach*reach) continue;
      const float facing=-dot3(s.n,toward);
      if (facing<=0) continue;
      const float distance=std::sqrt(d2), inv=1.0f/distance, sourceCos=facing*inv;
      if (sourceCos<1e-4f) continue;
      if (checkVisibility && !unblocked(occupied.data(),v,toCell,distance,x,y,z,s.x,s.y,s.z)) continue;
      // The Lambertian patch form factor is (cos_i cos_j A_j)/(pi r^2).
      // A finite-area softening bounds near-field exchange; the fade suppresses
      // abrupt cutoff at the edge of the cache's finite neighborhood.
      const float geometric=std::min(0.8f,s.area/(pi*(d2+0.25f*s.area))) * sourceCos;
      const float scale=geometric*clamp01((reach-distance)/(0.65f*reach))*inv;
      out.to.push_back({{std::abs(toward.x)*scale,std::abs(toward.y)*scale,std::abs(toward.z)*scale},
                        int8_t(dx),int8_t(dy),
                        uint8_t((toward.x<0 ? 1:0)|(toward.y<0 ? 2:0)|(toward.z<0 ? 4:0))});
    }
  }
  out.at.back()=uint32_t(out.to.size());
  return out;
}

void scatter(WorldGiVolume& v, const std::vector<Source>& sources,
             const std::vector<SourcePaths>& paths, int radius, uint32_t threads) {
  std::vector<size_t> first(v.nz+1,sources.size());  // sources are sorted by z
  for (size_t i=sources.size();i-->0;) first[sources[i].z]=i;
  for (size_t z=v.nz;z-->0;) first[z]=std::min(first[z],first[z+1]);
  slabs(v.nz,threads,[&](int z,int) {
    const size_t to=first[std::min(int(v.nz),z+radius+1)];
    for (size_t i=first[std::max(0,z-radius)];i<to;++i) {
      const Source& s=sources[i];
      const V light=s.radiance;
      if (s.area<=0 || max3(light)<=1e-5f) continue;
      const SourcePaths& p=paths[i];
      const int dz=z-s.z+radius;
      for (uint32_t n=p.at[dz],end=p.at[dz+1];n<end;++n) {
        const Transfer& t=p.to[n];
        const int x=s.x+t.dx, y=s.y+t.dy;
        if (unsigned(x)>=v.nx || unsigned(y)>=v.ny) continue;
        const size_t k=voxel(v,x,y,z)*3;
        for (int axis=0;axis<3;++axis) {
          float* rgb=v.rgb[2*axis+((t.sign>>axis)&1)].data()+k;
          rgb[0]+=light.x*t.axis[axis];
          rgb[1]+=light.y*t.axis[axis];
          rgb[2]+=light.z*t.axis[axis];
        }
      }
    }
  });
}

} // namespace

struct WorldGiCache::Paths {
  float step=0, reachCells=0;
  bool voxelVisibility=false;
  int x=0, y=0, z=0;                   // the lattice cell of the grid's first texel
  uint32_t nx=0, ny=0, nz=0;
  std::vector<uint8_t> occupied;
  std::vector<Source> sources;
  std::vector<SourcePaths> paths;
  std::unordered_map<uint64_t,uint32_t> found;  // by lattice cell and face
};
WorldGiCache::WorldGiCache() : paths(std::make_unique<Paths>()) {}
WorldGiCache::~WorldGiCache() = default;

namespace {

uint64_t latticeKey(int x, int y, int z, uint64_t key) {
  const auto u=[](int c) { return uint64_t(uint32_t(c+(1<<19))&0xfffffu); };
  return ((u(z)<<40|u(y)<<20|u(x))<<3)|(key%6);
}

/// Every source's paths, those of the last bake wherever nothing near the source has changed.
std::vector<SourcePaths> allPaths(const WorldGiVolume& v, const std::vector<Source>& sources,
                                  const std::vector<uint8_t>& occupied, const WorldGiConfig& config,
                                  WorldGiCache* cache, int gx, int gy, int gz) {
  std::vector<SourcePaths> out(sources.size());
  const int radius=int(std::ceil(config.reachCells));
  std::vector<int64_t> from(sources.size(),-1);
  WorldGiCache::Paths* was=cache ? cache->paths.get() : nullptr;
  if (was && was->step==v.step && was->reachCells==config.reachCells && was->voxelVisibility==config.voxelVisibility) {
    // The cells a changed cell can stand between a source and its texels.
    std::vector<uint8_t> dirty(v.count(),0);
    const auto spoil=[&](int x,int y,int z) {
      const int x0=std::max(0,x-radius-1), x1=std::min(int(v.nx)-1,x+radius+1);
      if (x0>x1) return;
      for (int cz=std::max(0,z-radius-1);cz<=std::min(int(v.nz)-1,z+radius+1);++cz)
        for (int cy=std::max(0,y-radius-1);cy<=std::min(int(v.ny)-1,y+radius+1);++cy)
          std::memset(dirty.data()+voxel(v,x0,cy,cz),1,size_t(x1-x0+1));
    };
    const int sx=gx-was->x, sy=gy-was->y, sz=gz-was->z;  // new cell + shift = old cell
    for (int z=0;z<int(v.nz);++z) for (int y=0;y<int(v.ny);++y) for (int x=0;x<int(v.nx);++x) {
      const int ox=x+sx, oy=y+sy, oz=z+sz;
      const bool inside=unsigned(ox)<was->nx && unsigned(oy)<was->ny && unsigned(oz)<was->nz;
      const bool before=inside && was->occupied[(size_t(oz)*was->ny+oy)*was->nx+ox];
      if (before!=(occupied[voxel(v,x,y,z)]!=0)) spoil(x,y,z);
    }
    // Cells the grid no longer covers.
    if (sx || sy || sz || was->nx!=v.nx || was->ny!=v.ny || was->nz!=v.nz)
      for (int z=0;z<int(was->nz);++z) for (int y=0;y<int(was->ny);++y) for (int x=0;x<int(was->nx);++x) {
        const int nx=x-sx, ny=y-sy, nz=z-sz;
        if (unsigned(nx)<v.nx && unsigned(ny)<v.ny && unsigned(nz)<v.nz) continue;
        if (was->occupied[(size_t(z)*was->ny+y)*was->nx+x]) spoil(nx,ny,nz);
      }
    for (size_t i=0;i<sources.size();++i) {
      const Source& s=sources[i];
      if (dirty[voxel(v,s.x,s.y,s.z)]) continue;
      const auto at=was->found.find(latticeKey(s.x+gx,s.y+gy,s.z+gz,s.key));
      if (at==was->found.end()) continue;
      const Source& o=was->sources[at->second];
      if (std::memcmp(&o.p,&s.p,sizeof(V))==0 && std::memcmp(&o.n,&s.n,sizeof(V))==0 && o.area==s.area) from[i]=at->second;
    }
  }
  uint32_t reused=0;
  std::vector<uint32_t> fresh;
  for (size_t i=0;i<sources.size();++i) {
    if (from[i]>=0) out[i]=std::move(was->paths[size_t(from[i])]), ++reused;
    else fresh.push_back(uint32_t(i));
  }
  shared(fresh.size(),config.threads,[&](size_t n) {
    out[fresh[n]]=pathsFrom(v,sources[fresh[n]],occupied,config.voxelVisibility,config.reachCells);
  });
  if (cache) cache->reused=reused;
  return out;
}

} // namespace

WorldGiVec3 sampleWorldGi(const WorldGiVolume& volume, WorldGiVec3 at, WorldGiVec3 normal) {
  if (volume.empty()) return {};
  const V n=unit(normal);
  const float w[6]={std::max(n.x,0.f),std::max(-n.x,0.f),std::max(n.y,0.f),
                    std::max(-n.y,0.f),std::max(n.z,0.f),std::max(-n.z,0.f)};
  const float denom=std::max(w[0]+w[1]+w[2]+w[3]+w[4]+w[5],1e-5f);
  V result{};
  for (int i=0;i<6;++i) if (w[i]>0) result=add(result,mul(readTrilinear(volume,i,at),w[i]/denom));
  return result;
}

float sampleWorldSky(const WorldGiVolume& volume, WorldGiVec3 at, WorldGiVec3 normal) {
  if (volume.empty() || volume.sky[0].empty()) return 1.f;
  const V n=unit(normal);
  const float weights[6]={std::max(n.x,0.f),std::max(-n.x,0.f),std::max(n.y,0.f),
                          std::max(-n.y,0.f),std::max(n.z,0.f),std::max(-n.z,0.f)};
  float sum=0,weight=0;
  for (int i=0;i<6;++i) if (weights[i]>0) {
    sum+=weights[i]*sampleScalar(volume,volume.sky[i],at,0,1);
    weight+=weights[i];
  }
  return weight>0 ? std::clamp(sum/weight,0.f,1.f) : 1.f;
}

std::array<float,4> sampleWorldStudio(const WorldGiVolume& volume,WorldGiVec3 at) {
  std::array<float,4> result{1.f,1.f,1.f,1.f};
  if (volume.empty() || volume.studio.empty()) return result;
  for (int i=0;i<4;++i) result[i]=std::clamp(sampleScalar(volume,volume.studio,at,i,4),0.f,1.f);
  return result;
}

WorldGiVolume bakeWorldGi(const std::vector<WorldGiSurfel>& surfaces,
                          WorldGiVec3 low, WorldGiVec3 high,
                          const std::array<WorldGiLight,4>& lights,
                          float whiteWorldStrength,
                          const WorldGiConfig& config, WorldGiCache* cache) {
  WorldGiVolume v;
  if (surfaces.empty() || config.maxCells<64 || config.maxAxis<4) return v;
  float step=std::max(config.desiredCell,2.0f);
  const V span={std::max(high.x-low.x,1.0f),std::max(high.y-low.y,1.0f),std::max(high.z-low.z,1.0f)};
  // Grow the cell size uniformly on large models; no 3D texture can exceed the
  // M1-friendly limits. The cell volume always encloses the full scene.
  // A movie keeps the cell size it started with, and room for pieces that fly high.
  uint32_t maxCells=config.maxCells, maxAxis=config.maxAxis;
  if (cache && cache->paths->step>0) step=cache->paths->step, maxCells*=4, maxAxis*=2;
  int gx=0, gy=0, gz=0;
  for (int tries=0;tries<64;++tries) {
    if (cache) {
      gx=int(std::floor(low.x/step))-2, gy=int(std::floor(low.y/step))-2, gz=int(std::floor(low.z/step))-2;
      v.nx=uint32_t(int(std::ceil((low.x+span.x)/step))-gx+3);
      v.ny=uint32_t(int(std::ceil((low.y+span.y)/step))-gy+3);
      v.nz=uint32_t(int(std::ceil((low.z+span.z)/step))-gz+3);
    } else {
      v.nx=static_cast<uint32_t>(std::ceil(span.x/step))+5;
      v.ny=static_cast<uint32_t>(std::ceil(span.y/step))+5;
      v.nz=static_cast<uint32_t>(std::ceil(span.z/step))+5;
    }
    if (v.nx<=maxAxis && v.ny<=maxAxis && v.nz<=maxAxis && v.count()<=maxCells) break;
    step*=1.18f;
  }
  if (v.nx>maxAxis || v.ny>maxAxis || v.nz>maxAxis || v.count()>maxCells) return {};
  v.step=step;
  v.origin=cache ? V{gx*step,gy*step,gz*step} : V{low.x-2*step,low.y-2*step,low.z-2*step};
  for (auto& a : v.rgb) a.assign(v.count()*3,0.f);

  // Merge many triangles/studs into one outgoing patch per occupied voxel and
  // principal normal. Distinct sides of a thin plate do NOT cancel each other.
  std::unordered_map<uint64_t,Accum> cells;
  cells.reserve(std::min<size_t>(surfaces.size(),v.count()*2));
  for (const auto& s : surfaces) {
    if (!(s.area>1e-6f) || !std::isfinite(s.area) ||
        !std::isfinite(s.point.x) || !std::isfinite(s.point.y) || !std::isfinite(s.point.z)) continue;
    const int x=cell(s.point.x,v.origin.x,step,int(v.nx));
    const int y=cell(s.point.y,v.origin.y,step,int(v.ny));
    const int z=cell(s.point.z,v.origin.z,step,int(v.nz));
    const V n=unit(s.normal);
    if (length3(n)<0.5f) continue;
    const uint64_t key=static_cast<uint64_t>(voxel(v,x,y,z))*6 + face(n);
    Accum& a=cells[key];
    const float weight=std::min(s.area,step*step*12.0f);
    a.p=add(a.p,mul(s.point,weight));
    a.n=add(a.n,mul(n,weight));
    a.a=add(a.a,mul(s.albedo,weight));
    a.emissionArea+=static_cast<double>(s.emission)*weight;
    a.area+=weight;
  }
  std::vector<Source> sources;
  sources.reserve(cells.size());
  std::vector<uint8_t> occupied(v.count(),0);
  for (const auto& [key,a] : cells) {
    if (!(a.area>0)) continue;
    const uint64_t slot=key/6;
    const int x=int(slot%v.nx), y=int((slot/v.nx)%v.ny), z=int(slot/(static_cast<uint64_t>(v.nx)*v.ny));
    const float inv=1.f/static_cast<float>(a.area);
    Source s;
    s.p=mul(a.p,inv),s.n=unit(a.n),s.albedo=mul(a.a,inv);
    s.area=std::min(static_cast<float>(a.area),3.f*step*step);
    s.emission=static_cast<float>(a.emissionArea*inv);
    s.x=x,s.y=y,s.z=z,s.key=key;
    sources.push_back(s);
    occupied[slot]=1;
  }
  // Stable iteration order even if unordered_map rehashing changes. This also
  // makes numerical comparisons repeatable on macOS and portable C++ tests.
  std::sort(sources.begin(),sources.end(),[](const Source& a,const Source& b) {
    if (a.z!=b.z) return a.z<b.z;
    if (a.y!=b.y) return a.y<b.y;
    if (a.x!=b.x) return a.x<b.x;
    return a.key<b.key;
  });
  v.surfelCount=static_cast<uint32_t>(sources.size());

  // Cache soft visibility for direct studio lighting and environment fill. This
  // is independent of the camera and updated alongside the diffuse GI volume.
  bakeStudioOcclusion(v,occupied,lights,config.studioVisibility,config.threads);

  const float world=std::max(0.f,whiteWorldStrength);
  shared(sources.size(),config.threads,[&](size_t at) {
    Source& s=sources[at];
    // Match the plastic PT's diffuse world + four studio disks to first order.
    // Near-field occlusion is accounted for by the cache; exact source-light
    // shadows are not (a higher-quality bake would use the key shadow map).
    float direct=world;
    for (int i=0;i<4;++i) {
      const float lambert=std::max(0.f,dot3(s.n,unit(lights[i].toward)));
      if (lambert>0.f) {
        const float visibility=config.voxelVisibility ? studioVisibility(v,occupied,s,unit(lights[i].toward)) : 1.f;
        direct+=std::max(0.f,lights[i].strength)*(i==0 ? 1.f : 0.85f)*lambert*visibility/pi;
      }
    }
    s.radiance=add(mul(times(s.albedo,{direct,direct,direct}),0.94f),mul(s.albedo,s.emission));
  });
  auto exchange=allPaths(v,sources,occupied,config,cache,gx,gy,gz);
  const int radius=int(std::ceil(config.reachCells));
  scatter(v,sources,exchange,radius,config.threads);
  if (config.secondBounce) {
    // Jacobi-style second diffuse interaction. Evaluate the first-order field
    // without modifying it until all second-order outgoing radiances are known.
    shared(sources.size(),config.threads,[&](size_t item) {
      Source& s=sources[item];
      const V at=add(s.p,mul(s.n,step*0.4f));
      const V incoming=sampleWorldGi(v,at,s.n);
      s.radiance=mul(times(incoming,s.albedo),0.88f);
    });
    scatter(v,sources,exchange,radius,config.threads);
  }
  if (cache) {
    WorldGiCache::Paths& keep=*cache->paths;
    keep.step=v.step,keep.reachCells=config.reachCells,keep.voxelVisibility=config.voxelVisibility;
    keep.x=gx,keep.y=gy,keep.z=gz,keep.nx=v.nx,keep.ny=v.ny,keep.nz=v.nz;
    keep.found.clear();
    for (size_t i=0;i<sources.size();++i)
      keep.found[latticeKey(sources[i].x+gx,sources[i].y+gy,sources[i].z+gz,sources[i].key)]=uint32_t(i);
    keep.occupied=std::move(occupied),keep.sources=std::move(sources),keep.paths=std::move(exchange);
  }
  for (auto& axis : v.rgb) for (float& c : axis) {
    c=std::clamp(c*config.bounceStrength,0.0f,6.0f);
  }
  return v;
}

} // namespace bmr
