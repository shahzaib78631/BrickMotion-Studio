// Shared by every shader. All of native/render/shaders is compiled as one text, this file first.
//
// Conventions:
// - World space is the model's (LDU, -y up) less the scene's origin, so numbers stay small.
// - Depth is reversed: the near plane is depth 1 and the far plane 0, cleared to 0, tested
//   greater-or-equal. That keeps depth precision far from the eye, which large models need.
// - Colour is linear until the last pass, which applies the tone curve and writes sRGB.
// - The colour target holds colour multiplied by coverage, with coverage in alpha: where
//   nothing is drawn it is (0, 0, 0, 0), and the last pass puts the background there.
#include <metal_stdlib>
using namespace metal;

// One per frame. Must match FrameUniforms in src/metal/impl.h field for field.
struct FrameUniforms {
  float4x4 viewProj;      // world to clip
  float4x4 shadowProj;    // world to the key light's shadow map (xy 0..1, z depth)
  float4 eye;             // xyz: the eye, world
  float4 background;      // rgb, linear
  float4 viewport;        // width, height, 1/width, 1/height, pixels
  float4 switches;        // x: shadows, y: ambient occlusion, z: debug, w: transparency
  float4 floorPlane;      // x: the floor's y (world), y: how far it reaches from its centre, z: shadow texel size (LDU), w: shadow bias in texels
  float4 floorCentre;     // x, y: the floor's centre (world x and z), z: how much full shadow darkens it, w: kOitDepthScale
  float4 lens;            // x: tan of half the vertical angle of view; y, z: pixels per LDU where outlines are gone and fully shown
  float4 selection;       // rgb: the outline's colour, linear; w: its width in pixels, 0 when nothing selected is in view
  float4 lights[4];       // xyz: toward each of the four lights, world; w: its strength (lights[0] is the key, which casts the shadow)
  float4 rig;             // x: the white world's strength; y: sin^2 of each light's angular radius; z: the power occlusion is raised to on bricks
  float4x4 heightProj;    // world to the height map (floor_light.metal)
  float4 floorLook;       // x, y: nearest and furthest a floor point looks (LDU); z: 1 when the floor's light is worked out; w: the power the sky's share is raised to
  float4 glass;           // x: glass's absorption, y: the floor's level seen through glass, z: glass's IOR (tolerances.h kGlass*)
  float4 grid;            // x: spacing, y/z: model origin modulo spacing
  float4 floorCasters;    // min x/z, max x/z of the geometry in the height map
  float4 neuralGlass0;    // neural dielectric glass & floor transport params 0
  float4 neuralGlass1;    // neural dielectric glass & micro-geometry params 1
  float4 plastic;         // x: matched plastic BRDF, y: fill share (0.85), z: mask mode, w: world GI active
};

// Trained weights for the Metal Neural Shader (must match bmr::NeuralWeights in src/metal/neural_weights.h).
struct NeuralWeights {
  float4 w1[24][4];       // Layer 1 encoder: 16 in (4x float4) -> 24 hidden
  float4 b1[6];           // Layer 1 bias (24 floats)
  float4 w2[24][8];       // Layer 2 spatial-graph residual block: 32 in (24 self + 8 threadgroup 3x3 bilateral latent) -> 24 hidden
  float4 b2[6];           // Layer 2 bias (24 floats)
  float4 filmGamma[24];   // FiLM light-view angle scale conditioning: 4 cond -> 24 hidden
  float4 filmBeta[24];    // FiLM light-view angle shift conditioning: 4 cond -> 24 hidden
  float4 w3[16][10];      // Layer 3 decoder with input skip: 40 in (24 h2 + 16 x) -> 16 hidden
  float4 b3[4];           // Layer 3 bias (16 floats)
  float4 w4[8][4];        // Layer 4 radiometric head: 16 in -> 8 physical transport channels (2x float4)
  float4 b4[2];           // Layer 4 bias (8 floats)
  float4 glassParams[4];  // Learned multi-wall dielectric glass, micro-geometry & floor transport coefficients
};

// One per draw. Must match DrawUniforms in src/metal/impl.h.
struct DrawUniforms {
  float4 base;     // rgb linear, a: opacity
  float4 surface;  // roughness, metalness, clearcoat, 1 if the group is a placeholder
  float4 edge;     // rgb linear, a: opacity of outline lines
  float4 flip;     // x: -1 for mirrored instances (their normals come out inverted), else 1; y: the walls a face stands for (glass): 2 for a box, the two a ray through the part crosses, else 1
  float4 sphere;   // the part's bounding sphere: centre (part space), radius
};

// One per piece. Must match bmr::Instance (include/bmr/scene.h): 56 bytes.
struct InstanceData {
  packed_float4 r0, r1, r2;  // rows of the 3x4 matrix, part space to world
  uint piece;
  uint flags;                // bit 0 mirrored, bit 1 selected, bit 2 hidden
};

float3 placePoint(InstanceData i, float3 p) { return float3(dot(float4(i.r0).xyz, p) + i.r0[3], dot(float4(i.r1).xyz, p) + i.r1[3], dot(float4(i.r2).xyz, p) + i.r2[3]); }

// A normal carried by the same matrix: by its cofactors, which is right for any matrix that
// does not squash the part flat. A mirroring matrix turns it inward; DrawUniforms::flip undoes that.
float3 placeNormal(InstanceData i, float3 n) {
  float3 c0 = float3(i.r0[0], i.r1[0], i.r2[0]), c1 = float3(i.r0[1], i.r1[1], i.r2[1]), c2 = float3(i.r0[2], i.r1[2], i.r2[2]);
  return normalize(cross(c1, c2) * n.x + cross(c2, c0) * n.y + cross(c0, c1) * n.z);
}

float3 linearFromSrgb(float3 c) { return mix(c / 12.92, pow((c + 0.055) / 1.055, float3(2.4)), step(float3(0.04045), c)); }

// The key light's soft shadow (shadow.metal): 1 lit, 0 in shadow.
float keyShadow(float3 world, float3 n, constant FrameUniforms& frame, depth2d<float> shadowMap, sampler shadowSampler, float turn);
// What share of each light reaches the floor through each direction and elevation bin.
struct FloorBins {
  ushort weights[4][48][5];
  uint total[4][4];
  float4 lit;
  float4 rays[48];
};
// The share of a white floor's light that reaches the floor at `world` (floor_light.metal).
float floorLight(float3 world, constant FrameUniforms& frame, constant FloorBins& bins, texture2d<float> heights, uint2 cell, bool sky, bool key);
// How much the floor's light counts at `world`: all of it near the model, none toward the rim.
inline float floorFade(float3 world, constant FrameUniforms& frame) {
  float reach = frame.floorPlane.y;
  return 1.0 - smoothstep(0.15 * reach, 0.35 * reach, length(world.xz - frame.floorCentre.xy));
}

// One of 16 turns, a different one at each of the 16 places in a 4 x 4 tile (in Bayer's order,
// so neighbours differ most): a 4 x 4 average sees each once.
inline float tileTurn(uint2 at) {
  const uint bayer[16] = {0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5};
  return float(bayer[(at.y & 3) * 4 + (at.x & 3)]) * (6.2831853 / 16.0);
}

// A triangle that covers the screen, from the vertex number alone.
struct ScreenOut {
  float4 position [[position]];
  float2 uv;  // 0..1, (0, 0) at the top left
};
vertex ScreenOut screenVertex(uint id [[vertex_id]]) {
  float2 p = float2((id << 1) & 2, id & 2);
  ScreenOut out;
  out.position = float4(p * 2.0 - 1.0, 0.0, 1.0);
  out.uv = float2(p.x, 1.0 - p.y);
  return out;
}

// Directional albedo of height-correlated Smith GGX (alpha = roughness^2), integrated offline
// (scratchpad dfg_table.py, 512x512 quadrature). Schlick: E = F0 * A + B. D: exact dielectric Fresnel at IOR 1.5,
// what Cycles' Principled BSDF reflects off non-metals (its GlossyColor pass is this albedo). The Karis analytic
// fit this replaces read 0.72 of Cycles' glossy colour on Sponza (up to 2x low at grazing angles on rough stone).
// rows roughness 0..1 (17), columns nv 0.02..1 (17)
constant float kWrDfgA[289] = {
  0.0984f,0.2764f,0.4872f,0.6460f,0.7627f,0.8464f,0.9046f,0.9437f,0.9687f,0.9840f,0.9926f,0.9970f,0.9990f,0.9998f,1.0000f,1.0000f,1.0000f,
  0.1038f,0.2779f,0.4877f,0.6460f,0.7627f,0.8463f,0.9046f,0.9436f,0.9687f,0.9839f,0.9926f,0.9970f,0.9990f,0.9998f,1.0000f,1.0000f,1.0000f,
  0.1739f,0.2986f,0.4944f,0.6480f,0.7627f,0.8455f,0.9035f,0.9425f,0.9677f,0.9832f,0.9919f,0.9965f,0.9987f,0.9997f,0.9999f,1.0000f,1.0000f,
  0.3093f,0.3569f,0.5116f,0.6524f,0.7617f,0.8424f,0.8997f,0.9388f,0.9645f,0.9804f,0.9897f,0.9947f,0.9972f,0.9983f,0.9987f,0.9989f,0.9980f,
  0.4477f,0.4524f,0.5462f,0.6596f,0.7579f,0.8342f,0.8903f,0.9297f,0.9562f,0.9732f,0.9836f,0.9894f,0.9924f,0.9936f,0.9947f,0.9954f,0.9959f,
  0.5649f,0.5558f,0.6001f,0.6758f,0.7535f,0.8203f,0.8727f,0.9115f,0.9387f,0.9568f,0.9693f,0.9773f,0.9822f,0.9850f,0.9867f,0.9879f,0.9889f,
  0.6576f,0.6455f,0.6602f,0.7017f,0.7532f,0.8035f,0.8470f,0.8827f,0.9109f,0.9316f,0.9460f,0.9560f,0.9630f,0.9677f,0.9711f,0.9736f,0.9756f,
  0.7284f,0.7149f,0.7128f,0.7288f,0.7557f,0.7874f,0.8210f,0.8506f,0.8752f,0.8954f,0.9110f,0.9231f,0.9322f,0.9392f,0.9446f,0.9489f,0.9524f,
  0.7811f,0.7647f,0.7508f,0.7491f,0.7584f,0.7764f,0.7960f,0.8161f,0.8349f,0.8518f,0.8663f,0.8786f,0.8888f,0.8973f,0.9045f,0.9106f,0.9158f,
  0.8193f,0.7979f,0.7738f,0.7602f,0.7594f,0.7632f,0.7713f,0.7814f,0.7926f,0.8038f,0.8147f,0.8248f,0.8341f,0.8426f,0.8502f,0.8572f,0.8635f,
  0.8463f,0.8180f,0.7838f,0.7640f,0.7523f,0.7464f,0.7445f,0.7456f,0.7488f,0.7533f,0.7588f,0.7647f,0.7709f,0.7772f,0.7834f,0.7896f,0.7956f,
  0.8648f,0.8278f,0.7840f,0.7577f,0.7380f,0.7238f,0.7138f,0.7072f,0.7030f,0.7008f,0.7002f,0.7008f,0.7024f,0.7047f,0.7077f,0.7111f,0.7149f,
  0.8767f,0.8298f,0.7782f,0.7432f,0.7165f,0.6955f,0.6787f,0.6653f,0.6547f,0.6463f,0.6398f,0.6348f,0.6312f,0.6288f,0.6273f,0.6267f,0.6268f,
  0.8835f,0.8258f,0.7659f,0.7230f,0.6893f,0.6620f,0.6393f,0.6202f,0.6041f,0.5903f,0.5785f,0.5685f,0.5600f,0.5527f,0.5466f,0.5416f,0.5374f,
  0.8866f,0.8173f,0.7485f,0.6979f,0.6578f,0.6247f,0.5967f,0.5727f,0.5519f,0.5336f,0.5175f,0.5032f,0.4906f,0.4792f,0.4691f,0.4601f,0.4520f,
  0.8867f,0.8057f,0.7276f,0.6695f,0.6232f,0.5848f,0.5522f,0.5240f,0.4993f,0.4775f,0.4580f,0.4405f,0.4247f,0.4104f,0.3974f,0.3854f,0.3745f,
  0.8846f,0.7923f,0.7046f,0.6389f,0.5868f,0.5436f,0.5070f,0.4754f,0.4477f,0.4232f,0.4013f,0.3817f,0.3639f,0.3477f,0.3329f,0.3193f,0.3068f};
constant float kWrDfgB[289] = {
  0.8949f,0.7228f,0.5126f,0.3540f,0.2373f,0.1536f,0.0954f,0.0563f,0.0313f,0.0160f,0.0074f,0.0030f,0.0010f,0.0002f,0.0000f,0.0000f,0.0000f,
  0.8719f,0.7194f,0.5115f,0.3536f,0.2372f,0.1536f,0.0954f,0.0564f,0.0313f,0.0161f,0.0074f,0.0030f,0.0010f,0.0002f,0.0000f,0.0000f,0.0000f,
  0.7130f,0.6638f,0.4953f,0.3473f,0.2347f,0.1528f,0.0953f,0.0566f,0.0316f,0.0163f,0.0076f,0.0031f,0.0010f,0.0003f,0.0000f,0.0000f,0.0000f,
  0.5929f,0.5443f,0.4428f,0.3249f,0.2251f,0.1491f,0.0944f,0.0568f,0.0321f,0.0169f,0.0081f,0.0034f,0.0012f,0.0003f,0.0001f,0.0000f,0.0000f,
  0.4811f,0.4316f,0.3621f,0.2810f,0.2035f,0.1394f,0.0908f,0.0561f,0.0326f,0.0177f,0.0088f,0.0039f,0.0015f,0.0005f,0.0001f,0.0000f,0.0000f,
  0.3806f,0.3392f,0.2834f,0.2267f,0.1714f,0.1225f,0.0829f,0.0532f,0.0322f,0.0182f,0.0096f,0.0045f,0.0019f,0.0007f,0.0002f,0.0000f,0.0000f,
  0.2973f,0.2638f,0.2185f,0.1762f,0.1366f,0.1011f,0.0713f,0.0477f,0.0302f,0.0180f,0.0100f,0.0051f,0.0023f,0.0009f,0.0003f,0.0001f,0.0000f,
  0.2315f,0.2041f,0.1676f,0.1350f,0.1057f,0.0800f,0.0581f,0.0404f,0.0267f,0.0167f,0.0098f,0.0053f,0.0026f,0.0012f,0.0004f,0.0001f,0.0000f,
  0.1808f,0.1579f,0.1284f,0.1029f,0.0808f,0.0618f,0.0458f,0.0327f,0.0223f,0.0146f,0.0090f,0.0051f,0.0027f,0.0013f,0.0005f,0.0002f,0.0000f,
  0.1422f,0.1228f,0.0988f,0.0786f,0.0616f,0.0473f,0.0354f,0.0257f,0.0180f,0.0121f,0.0077f,0.0047f,0.0026f,0.0013f,0.0006f,0.0002f,0.0000f,
  0.1131f,0.0964f,0.0766f,0.0604f,0.0471f,0.0361f,0.0271f,0.0199f,0.0142f,0.0098f,0.0064f,0.0040f,0.0023f,0.0012f,0.0006f,0.0002f,0.0000f,
  0.0912f,0.0766f,0.0599f,0.0467f,0.0361f,0.0276f,0.0208f,0.0153f,0.0110f,0.0077f,0.0052f,0.0033f,0.0020f,0.0011f,0.0005f,0.0002f,0.0000f,
  0.0747f,0.0617f,0.0474f,0.0365f,0.0279f,0.0212f,0.0159f,0.0117f,0.0085f,0.0060f,0.0041f,0.0027f,0.0016f,0.0009f,0.0005f,0.0002f,0.0000f,
  0.0622f,0.0503f,0.0379f,0.0288f,0.0218f,0.0164f,0.0123f,0.0090f,0.0065f,0.0046f,0.0032f,0.0021f,0.0013f,0.0008f,0.0004f,0.0002f,0.0000f,
  0.0526f,0.0417f,0.0307f,0.0229f,0.0171f,0.0128f,0.0095f,0.0069f,0.0050f,0.0035f,0.0024f,0.0016f,0.0010f,0.0006f,0.0003f,0.0002f,0.0000f,
  0.0452f,0.0349f,0.0251f,0.0184f,0.0136f,0.0100f,0.0074f,0.0054f,0.0039f,0.0027f,0.0019f,0.0013f,0.0008f,0.0005f,0.0003f,0.0001f,0.0000f,
  0.0395f,0.0297f,0.0208f,0.0150f,0.0109f,0.0079f,0.0058f,0.0042f,0.0030f,0.0021f,0.0015f,0.0010f,0.0006f,0.0004f,0.0002f,0.0001f,0.0000f};
constant float kWrDfgD[289] = {
  0.8820f,0.7003f,0.4997f,0.3610f,0.2642f,0.1959f,0.1476f,0.1134f,0.0892f,0.0722f,0.0603f,0.0522f,0.0468f,0.0433f,0.0413f,0.0403f,0.0400f,
  0.8588f,0.6970f,0.4988f,0.3607f,0.2641f,0.1959f,0.1476f,0.1134f,0.0892f,0.0722f,0.0603f,0.0522f,0.0468f,0.0433f,0.0413f,0.0403f,0.0400f,
  0.6997f,0.6441f,0.4845f,0.3554f,0.2619f,0.1950f,0.1474f,0.1134f,0.0893f,0.0723f,0.0604f,0.0523f,0.0469f,0.0434f,0.0413f,0.0403f,0.0400f,
  0.5830f,0.5315f,0.4374f,0.3358f,0.2533f,0.1913f,0.1458f,0.1129f,0.0893f,0.0725f,0.0606f,0.0525f,0.0470f,0.0435f,0.0414f,0.0403f,0.0399f,
  0.4793f,0.4286f,0.3652f,0.2968f,0.2335f,0.1814f,0.1411f,0.1108f,0.0885f,0.0724f,0.0608f,0.0527f,0.0472f,0.0436f,0.0414f,0.0403f,0.0399f,
  0.3886f,0.3470f,0.2960f,0.2485f,0.2037f,0.1643f,0.1317f,0.1059f,0.0861f,0.0713f,0.0604f,0.0527f,0.0473f,0.0437f,0.0414f,0.0402f,0.0397f,
  0.3147f,0.2816f,0.2398f,0.2038f,0.1714f,0.1427f,0.1180f,0.0976f,0.0814f,0.0687f,0.0591f,0.0520f,0.0469f,0.0434f,0.0411f,0.0398f,0.0392f,
  0.2566f,0.2297f,0.1958f,0.1671f,0.1425f,0.1211f,0.1028f,0.0874f,0.0746f,0.0644f,0.0564f,0.0503f,0.0457f,0.0425f,0.0404f,0.0391f,0.0384f,
  0.2118f,0.1894f,0.1614f,0.1382f,0.1187f,0.1023f,0.0884f,0.0767f,0.0669f,0.0589f,0.0525f,0.0475f,0.0437f,0.0409f,0.0390f,0.0377f,0.0370f,
  0.1775f,0.1582f,0.1347f,0.1156f,0.0999f,0.0868f,0.0759f,0.0668f,0.0592f,0.0530f,0.0479f,0.0439f,0.0408f,0.0385f,0.0368f,0.0357f,0.0351f,
  0.1513f,0.1341f,0.1139f,0.0979f,0.0849f,0.0742f,0.0654f,0.0581f,0.0521f,0.0472f,0.0431f,0.0399f,0.0374f,0.0355f,0.0340f,0.0330f,0.0324f,
  0.1312f,0.1155f,0.0976f,0.0839f,0.0729f,0.0640f,0.0567f,0.0507f,0.0458f,0.0417f,0.0384f,0.0358f,0.0337f,0.0320f,0.0308f,0.0299f,0.0293f,
  0.1157f,0.1010f,0.0849f,0.0728f,0.0633f,0.0556f,0.0494f,0.0443f,0.0402f,0.0368f,0.0340f,0.0317f,0.0299f,0.0284f,0.0272f,0.0264f,0.0257f,
  0.1037f,0.0895f,0.0747f,0.0638f,0.0553f,0.0486f,0.0432f,0.0388f,0.0352f,0.0322f,0.0298f,0.0278f,0.0261f,0.0248f,0.0237f,0.0228f,0.0221f,
  0.0942f,0.0803f,0.0664f,0.0564f,0.0487f,0.0427f,0.0379f,0.0340f,0.0308f,0.0282f,0.0260f,0.0241f,0.0226f,0.0213f,0.0203f,0.0194f,0.0187f,
  0.0867f,0.0729f,0.0596f,0.0502f,0.0432f,0.0377f,0.0333f,0.0298f,0.0269f,0.0245f,0.0225f,0.0208f,0.0194f,0.0182f,0.0171f,0.0162f,0.0155f,
  0.0807f,0.0668f,0.0539f,0.0450f,0.0384f,0.0333f,0.0293f,0.0260f,0.0234f,0.0212f,0.0193f,0.0178f,0.0164f,0.0153f,0.0143f,0.0135f,0.0127f};

inline float3 wrDfgLookup(float roughness, float nv) {
  float x = saturate(roughness) * 16.0f, y = saturate((nv - 0.02f) / 0.98f) * 16.0f;
  int i0 = min(int(x), 15), j0 = min(int(y), 15);
  float fx = x - float(i0), fy = y - float(j0);
  int k00 = i0 * 17 + j0, k01 = k00 + 1, k10 = k00 + 17, k11 = k10 + 1;
  float3 t00 = float3(kWrDfgA[k00], kWrDfgB[k00], kWrDfgD[k00]), t01 = float3(kWrDfgA[k01], kWrDfgB[k01], kWrDfgD[k01]);
  float3 t10 = float3(kWrDfgA[k10], kWrDfgB[k10], kWrDfgD[k10]), t11 = float3(kWrDfgA[k11], kWrDfgB[k11], kWrDfgD[k11]);
  return mix(mix(t00, t01, fy), mix(t10, t11, fy), fx);
}
