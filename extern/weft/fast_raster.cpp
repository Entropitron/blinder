#include <cmath>
#include <cstdint>
#include <algorithm>
#include <cstdlib>
#include <vector>
#if defined(_OPENMP)
#include <omp.h>
#endif

static int raster_thread_count() {
    const char* raw = std::getenv("BLINDER_WEFT_RASTER_THREADS");
    if (raw == nullptr || raw[0] == '\0') {
        raw = std::getenv("OMP_NUM_THREADS");
    }
    int threads = 4;
    if (raw != nullptr && raw[0] != '\0') {
        int parsed = std::atoi(raw);
        if (parsed > 0) {
            threads = parsed;
        }
    }
    return threads;
}

extern "C" {

// Rasterize M orthographic views of a normalized triangle mesh (fits in [-1, 1]^3).
// V: (nV, 3) float32, VN: (nV, 3) float32 (unit vertex normals), T: (nF, 3) int32
// cam_dirs: (M, 3) float32 (camera position unit vectors looking at origin)
// cam_ups:  (M, 3) float32 (camera up hint vectors)
// out_rgb:  (M, H, W, 3) uint8
// out_fid:  (M, H, W) int32 (-1 background)
// out_ndv:  (M, H, W) float32
void rasterize_views(
    const float* V, const float* VN, const int32_t* T,
    int nV, int nF,
    const float* cam_dirs, const float* cam_ups, int M,
    int H, int W, float ortho_scale,
    uint8_t* out_rgb, int32_t* out_fid, float* out_ndv
) {
    #pragma omp parallel for schedule(static) num_threads(raster_thread_count())
    for (int m = 0; m < M; ++m) {
        // Build camera basis (right, up, forward = -dir)
        float dx = cam_dirs[3*m+0], dy = cam_dirs[3*m+1], dz = cam_dirs[3*m+2];
        float dlen = std::sqrt(dx*dx + dy*dy + dz*dz) + 1e-12f;
        dx /= dlen; dy /= dlen; dz /= dlen; // points from origin to camera

        float ux = cam_ups[3*m+0], uy = cam_ups[3*m+1], uz = cam_ups[3*m+2];
        // right = normalize(up x dir)
        float rx = uy*dz - uz*dy;
        float ry = uz*dx - ux*dz;
        float rz = ux*dy - uy*dx;
        float rlen = std::sqrt(rx*rx + ry*ry + rz*rz) + 1e-12f;
        rx /= rlen; ry /= rlen; rz /= rlen;
        // true up = dir x right
        ux = dy*rz - dz*ry;
        uy = dz*rx - dx*rz;
        uz = dx*ry - dy*rx;

        // 3-point studio light directions in camera space (key, fill, rim)
        const float l1x = 0.45f, l1y = 0.55f, l1z = 0.70f;
        const float l2x = -0.60f, l2y = 0.25f, l2z = 0.55f;
        const float l3x = 0.0f, l3y = 0.65f, l3z = -0.75f;

        int HW = H * W;
        uint8_t* rgb = out_rgb + (size_t)m * HW * 3;
        int32_t* fid = out_fid + (size_t)m * HW;
        float* ndv = out_ndv + (size_t)m * HW;
        std::vector<float> zbuf(HW, -1e9f);

        for (int i = 0; i < HW; ++i) {
            rgb[3*i+0] = 195; rgb[3*i+1] = 195; rgb[3*i+2] = 195;
            fid[i] = -1;
            ndv[i] = 0.0f;
        }

        // Project all vertices to screen space + camera-space normals
        std::vector<float> sx(nV), sy(nV), sz(nV);
        std::vector<float> cnx(nV), cny(nV), cnz(nV);
        float halfW = 0.5f * W, halfH = 0.5f * H;
        float invS = 1.0f / ortho_scale;
        for (int v = 0; v < nV; ++v) {
            float vx = V[3*v+0], vy = V[3*v+1], vz = V[3*v+2];
            float cx = vx*rx + vy*ry + vz*rz;
            float cy = vx*ux + vy*uy + vz*uz;
            float cz = vx*dx + vy*dy + vz*dz; // larger cz = closer to camera
            sx[v] = (cx * invS + 1.0f) * halfW;
            sy[v] = (1.0f - cy * invS) * halfH;
            sz[v] = cz;
            float nx = VN[3*v+0], ny = VN[3*v+1], nz = VN[3*v+2];
            cnx[v] = nx*rx + ny*ry + nz*rz;
            cny[v] = nx*ux + ny*uy + nz*uz;
            cnz[v] = nx*dx + ny*dy + nz*dz;
        }

        for (int f = 0; f < nF; ++f) {
            int i0 = T[3*f+0], i1 = T[3*f+1], i2 = T[3*f+2];
            float x0 = sx[i0], y0 = sy[i0], z0 = sz[i0];
            float x1 = sx[i1], y1 = sy[i1], z1 = sz[i1];
            float x2 = sx[i2], y2 = sy[i2], z2 = sz[i2];

            float area = (x1 - x0)*(y2 - y0) - (y1 - y0)*(x2 - x0);
            if (std::fabs(area) < 1e-6f) continue;
            float invA = 1.0f / area;

            int minX = std::max(0, (int)std::floor(std::min({x0, x1, x2})));
            int maxX = std::min(W - 1, (int)std::ceil(std::max({x0, x1, x2})));
            int minY = std::max(0, (int)std::floor(std::min({y0, y1, y2})));
            int maxY = std::min(H - 1, (int)std::ceil(std::max({y0, y1, y2})));
            if (minX > maxX || minY > maxY) continue;

            for (int py = minY; py <= maxY; ++py) {
                float pfy = py + 0.5f;
                for (int px = minX; px <= maxX; ++px) {
                    float pfx = px + 0.5f;
                    float w0 = ((x1 - pfx)*(y2 - pfy) - (y1 - pfy)*(x2 - pfx)) * invA;
                    float w1 = ((x2 - pfx)*(y0 - pfy) - (y2 - pfy)*(x0 - pfx)) * invA;
                    float w2 = 1.0f - w0 - w1;
                    if (w0 < -1e-5f || w1 < -1e-5f || w2 < -1e-5f) continue;

                    float z = w0*z0 + w1*z1 + w2*z2;
                    int idx = py * W + px;
                    if (z > zbuf[idx]) {
                        zbuf[idx] = z;
                        fid[idx] = f;
                        float nx = w0*cnx[i0] + w1*cnx[i1] + w2*cnx[i2];
                        float ny = w0*cny[i0] + w1*cny[i1] + w2*cny[i2];
                        float nz = w0*cnz[i0] + w1*cnz[i1] + w2*cnz[i2];
                        float nlen = std::sqrt(nx*nx + ny*ny + nz*nz) + 1e-8f;
                        nx /= nlen; ny /= nlen; nz /= nlen;
                        // Two-sided normal for shading robustness on thin shells
                        float nv = std::fabs(nz);
                        if (nz < 0.0f) { nx = -nx; ny = -ny; nz = -nz; }
                        ndv[idx] = nv;

                        float d1 = std::max(0.0f, nx*l1x + ny*l1y + nz*l1z);
                        float d2 = std::max(0.0f, nx*l2x + ny*l2y + nz*l2z);
                        float d3 = std::max(0.0f, nx*l3x + ny*l3y + nz*l3z);
                        float shade = 0.16f + 0.62f * d1 + 0.24f * d2 + 0.18f * d3;
                        // Subtle warm/cool clay tint + slight normal cue
                        float r = std::min(1.0f, shade * (0.95f + 0.04f * nx));
                        float g = std::min(1.0f, shade * (0.92f + 0.04f * ny));
                        float b = std::min(1.0f, shade * (0.88f + 0.04f * nz));
                        rgb[3*idx+0] = (uint8_t)(r * 255.0f);
                        rgb[3*idx+1] = (uint8_t)(g * 255.0f);
                        rgb[3*idx+2] = (uint8_t)(b * 255.0f);
                    }
                }
            }
        }
    }
}

}
