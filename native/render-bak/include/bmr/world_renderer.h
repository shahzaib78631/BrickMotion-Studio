#pragma once
// General-purpose New-Era Metal 3.1 Bindless Real-Time Path Tracing Renderer for native 3D scenes
// (.glb / .gltf / .obj + .mtl + DDS/PNG/JPG/TGA textures + .hdr skyboxes).
// No Apple headers appear here; drawables cross as void* (matching renderer.h).
#include <cstdint>
#include <filesystem>
#include <memory>
#include <string>
#include <vector>
#include "bm/math.h"
#include "bmr/camera.h"
#include "bmr/image.h"
#include "bmr/renderer.h"

namespace bmr {

/// Full PBR mesh vertex (48 bytes): position, smooth normal, UV0, tangent (xyz) + bitangent sign (w).
struct WorldVertex {
  float p[3];
  float n[3];
  float uv[2];
  float t[4];
};
static_assert(sizeof(WorldVertex) == 48);

enum class WorldTexFormat : uint32_t {
  RGBA8 = 0,
  BC1_RGBA = 1,
  BC3_RGBA = 2,
  BC5_RG = 3,
  BC7_RGBA = 4,
};

struct WorldTextureData {
  int width = 0, height = 0, mipCount = 1;
  WorldTexFormat format = WorldTexFormat::RGBA8;
  bool srgb = true;
  float meanRgb[3] = {1.0f, 1.0f, 1.0f};  // Linear average RGB for fast zero-stall diffuse GI bounces
  std::vector<uint8_t> bytes;
  std::vector<size_t> mipOffsets;
  std::vector<uint32_t> mipRowBytes;
  std::string debugName;
};

enum class WorldAlphaMode : int {
  Opaque = 0,
  Mask = 1,
  Blend = 2,
};

struct WorldMaterial {
  float baseColor[4] = {1.0f, 1.0f, 1.0f, 1.0f};  // linear RGB + alpha
  float emissive[3] = {0.0f, 0.0f, 0.0f};         // linear HDR emissive
  float metallic = 0.0f;
  float roughness = 0.55f;
  float clearcoat = 0.0f;
  float clearcoatRoughness = 0.05f;
  float transmission = 0.0f;
  float ior = 1.5f;
  float attenuationColor[3] = {1.0f, 1.0f, 1.0f};
  float attenuationDistance = 1e6f;
  float normalScale = 1.0f;
  float normalUvScale[2] = {1.0f, 1.0f};
  float albedoUvScale[2] = {1.0f, 1.0f};
  float alphaCutoff = 0.5f;
  WorldAlphaMode alphaMode = WorldAlphaMode::Opaque;
  bool doubleSided = false;
  bool normalIsBc5 = false;
  bool mrIsObjSpecular = false;  // OBJ map_Ks/Ns heuristic vs glTF G=roughness B=metallic
  bool thinGlass = false;        // Single-sheet architectural window (Fresnel refl + straight transmission)
  int albedoTex = -1;
  int normalTex = -1;
  int mrTex = -1;
  int emissiveTex = -1;
  int alphaTex = -1;
  int coatTex = -1;                       // KHR_materials_clearcoat clearcoatTexture (R = coat factor)
  float sheenColor[3] = {0.0f, 0.0f, 0.0f};  // KHR_materials_sheen sheenColorFactor (0 = no sheen)
  float sheenRoughness = 0.0f;
  std::string name;
};

struct WorldMesh {
  std::vector<WorldVertex> vertices;
  std::vector<uint32_t> indices;
  /// Optional previous-frame local positions (3 floats per vertex) for per-vertex motion vectors on
  /// deforming/fluid meshes. Empty for static meshes.
  std::vector<float> prevPositions;
  int material = 0;
  bm::Box bounds;
};

struct WorldInstance {
  uint32_t mesh = 0;
  // Column-major 4x4 local->world matrix.
  float model[16] = {1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1};
};

struct WorldAsset {
  std::vector<WorldMesh> meshes;
  std::vector<WorldInstance> instances;
  std::vector<WorldMaterial> materials;
  std::vector<WorldTextureData> textures;
  bm::Box bounds;
  // Recommended initial view if known from scene layout, else invalid (hasDefaultView == false).
  bool hasDefaultView = false;
  bm::Vec3 defaultEye{0, 0, 0};
  bm::Vec3 defaultTarget{0, 0, 0};
  double defaultFovDeg = 45.0;
};

/// True for native 3D scene formats (.glb, .gltf, .obj) handled directly without LDraw conversion.
bool isWorldAssetFile(const std::filesystem::path& path);

/// Loads .glb, .gltf, or .obj (+ .mtl + PNG/JPG/TGA/BC1-BC7 DDS textures) directly into a WorldAsset.
/// Coordinates are normalized to right-handed +Y UP (standard 3D/glTF/OBJ convention).
WorldAsset loadWorldAsset(const std::filesystem::path& path, std::string* error = nullptr);

struct WorldFrameOptions {
  bool clay = false;       ///< Architectural clay / white-model GI + RT shadow mode
  bool studioRig = false;  ///< White studio 4-softbox rig instead of outdoor sun + HDRI/physical sky
  bool floor = false;      ///< Infinite studio shadow-catcher floor under bounds.min.y
  bool debugMotionVectors = false;  ///< Visualize per-pixel screen-space motion vectors (color wheel)
  float sunDir[3] = {0.22f, 0.82f, 0.52f};  ///< Unit vector toward the sun (+Y up)
  float sunIntensity = 7.2f;
  float sunAngularRadius = 0.011f;  ///< Crisp physical solar disk half-angle (radians)
  float skyIntensity = 2.15f;
  float exposure = 1.24f;
  float background[3] = {0.96f, 0.96f, 0.96f};
  int maxSamples = 64;
  /// Export: fade the filtered lighting into each pixel's own unfiltered running mean while the view is still,
  /// so a long render converges to the path-traced answer instead of the denoiser's.
  bool converge = false;

  /// Tone curve applied after exposure.
  enum class Curve : int { Neutral = 0, Aces = 1, Standard = 2 };
  Curve curve = Curve::Neutral;
  float contrast = 1.0f;    ///< 1 = unchanged; pivots about display mid-grey
  float saturation = 1.0f;  ///< 1 = unchanged, 0 = grey
  /// Trace resolution as a share of the output (0.25..1); 0 lets the renderer choose by pixel count.
  float renderScale = 0.0f;
  bool lightBounce = true;  ///< indirect diffuse (multi-bounce GI)
  bool reflections = true;  ///< ray-traced / IBL specular reflections (sun and studio highlights stay)
  bool shadows = true;      ///< every shadow ray; off treats all lights as unoccluded
  bool relief = true;       ///< tangent-space normal maps
  /// Thin-lens depth of field: lens (aperture) radius in world units; 0 is a pinhole. The lens is
  /// sampled only while the camera is still, so a moving view stays sharp and a still one
  /// accumulates the blur over its samples.
  float lensRadius = 0.0f;
  float focusDistance = 0.0f;  ///< world units from the eye; 0 focuses on the camera's target

  /// Opt-in art-direction layer on top of the physically matched image. Every effect is off by
  /// default, and with all of them off the frame is bit-identical to the plain renderer.
  /// Lengths are relative to the scene's bounding-box diagonal so one setting suits any scale.
  struct Cinematic {
    /// Analytic exponential height fog with single scattering toward the sun (Henyey-Greenstein
    /// phase) plus isotropic sky ambient. Applied at trace resolution before TAA.
    bool fog = false;
    float fogDensity = 0.012f;     ///< optical depth across one scene diagonal at the base height
    float fogHeight = 0.0f;      ///< base height as a share of the scene height above its floor
    float fogFalloff = 1.5f;     ///< density falls by e^-falloff per diagonal of height
    float fogAnisotropy = 0.65f;  ///< Henyey-Greenstein g (forward scattering toward the sun)
    float fogColor[3] = {1.0f, 1.0f, 1.0f};  ///< scattering albedo
    float fogSkyDistance = 1.0f;  ///< distance (diagonals) the sky behind the scene is fogged over
    /// Screen-space sun shafts: radial blur of the visible-sky mask from the projected sun.
    bool shafts = false;
    float shaftStrength = 1.0f;
    /// Threshold-free bloom: HDR downsample/upsample mip chain mixed in before the tone curve.
    bool bloom = false;
    float bloomStrength = 0.04f;
    /// Lift / gamma / gain after the tone curve (display space). Defaults: a mild teal-and-warm look.
    bool grade = false;
    float lift[3] = {-0.012f, 0.004f, 0.022f};
    float gamma[3] = {1.0f, 1.0f, 1.02f};
    float gain[3] = {1.04f, 1.0f, 0.95f};
  } cinematic;
};

class WorldRenderer {
 public:
  static std::unique_ptr<WorldRenderer> create(const WorldAsset& asset, std::string* error = nullptr);
  ~WorldRenderer();
  WorldRenderer(const WorldRenderer&) = delete;
  WorldRenderer& operator=(const WorldRenderer&) = delete;

  /// Loads an equirectangular Radiance .hdr environment map for realistic skybox & IBL reflections.
  bool loadEnvironmentHdr(const std::filesystem::path& hdrPath);

  /// Streams a new frame of changing-topology mesh geometry (e.g. baked fluid simulation) into an
  /// existing mesh slot, rebuilding its PreferFastBuild BLAS and updating the TLAS. Optional
  /// `prevPositions` (3 floats per vertex in mesh-local space) drives per-vertex motion vectors in
  /// SVGF & TAAU without discarding temporal history.
  bool updateDynamicMesh(uint32_t meshIndex, const std::vector<WorldVertex>& vertices,
                         const std::vector<uint32_t>& indices,
                         const std::vector<float>* prevPositions = nullptr,
                         double* bvhBuildMs = nullptr);

  void resize(int width, int height);
  FrameStats draw(const Camera& camera, const WorldFrameOptions& options = {}, void* drawable = nullptr);
  Image readback();
  double lastGpuMs() const;
  const bm::Box& bounds() const;
  uint64_t triangleCount() const;
  uint32_t meshCount() const;
  uint32_t textureCount() const;
  void resetHistory();

 private:
  struct Impl;
  explicit WorldRenderer(std::unique_ptr<Impl> impl);
  std::unique_ptr<Impl> impl_;
};

}  // namespace bmr
