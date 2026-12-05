// SPDX-License-Identifier: GPL-3.0-or-later
// kart-recomp runtime: the console's service message format (HIPC transport + CMIF commands), read and written natively
// (docs/NATIVE_ENGINE.md, "native services").
//
// A game thread sends a service request by writing a message into the first 0x100 bytes of its thread-local area and calling
// SendSyncRequest; the reply is written back into the same place. The message is:
//   word 0: type (bits 0-15: 4 request, 5 control, 6/7 the same with context, 2 close), number of X / A / B / W buffer
//           descriptors (4 bits each from bit 16)
//   word 1: size of the raw data in words (bits 0-9), C buffer mode (bits 10-13), handle descriptor present (bit 31)
//   [handle descriptor: send process id (bit 0), copy handle count (bits 1-4), move handle count (bits 5-8); then the process id
//    (8 bytes) when sent, the copy handles, the move handles]
//   X descriptors (8 bytes each), A, B, W descriptors (12 bytes each)
//   raw data, starting at the next 16-byte boundary: [domain header (16 bytes) when the session is a domain]
//           "SFCI", version, command id (u64), arguments...  (replies: "SFCO", version, result (u64), values...)
//           [domain input object ids after the arguments; domain output object ids after the reply values]
//   C descriptors (8 bytes each) after the raw data.
//
// Request parses one message; Reply writes one. Standard library only (tests: tests/test_hipc.cpp).
#pragma once

#include <array>
#include <cstdint>
#include <cstring>
#include <vector>

namespace KartRuntime::Hipc {

constexpr size_t MessageSize = 0x100;
constexpr uint32_t MagicIn = 0x49434653;  // "SFCI"
constexpr uint32_t MagicOut = 0x4F434653; // "SFCO"

enum class Type : uint16_t { Close = 2, Request = 4, Control = 5, RequestWithContext = 6, ControlWithContext = 7 };
enum class DomainCommand : uint8_t { SendMessage = 1, CloseObject = 2 };
enum class Control : uint32_t { ConvertToDomain = 0, CopyFromDomain = 1, Clone = 2, QueryPointerBufferSize = 3, CloneEx = 4 };

struct Buffer {
    uint64_t address = 0;
    uint64_t size = 0;
    uint32_t extra = 0; ///< X: the descriptor's index ("counter"); A/B/W: the mapping flags
};

/// One parsed request.
struct Request {
    Type type{};
    bool valid = false;
    bool has_pid = false;
    uint64_t pid = 0;
    std::vector<uint32_t> copy_handles, move_handles;
    std::vector<Buffer> x, a, b, w, c;
    uint32_t c_mode = 0; ///< 0 none, 1 inline, 2 one descriptor, n>2: n-2 descriptors
    // Domain sessions only.
    bool has_domain = false;
    DomainCommand domain_command{};
    uint32_t object_id = 0;
    std::vector<uint32_t> input_objects;
    // CMIF payload.
    uint32_t command = 0;
    std::vector<uint8_t> data; ///< the arguments after the "SFCI" header

    /// Reads a message. `domain`: the session is a domain (request messages carry the domain header).
    static Request Parse(const uint8_t* msg, bool domain) {
        Request r;
        uint32_t w[MessageSize / 4];
        std::memcpy(w, msg, MessageSize);
        size_t i = 0;
        r.type = static_cast<Type>(w[0] & 0xFFFF);
        const uint32_t nx = (w[0] >> 16) & 15, na = (w[0] >> 20) & 15, nb = (w[0] >> 24) & 15, nw = (w[0] >> 28) & 15;
        const uint32_t data_words = w[1] & 0x3FF;
        r.c_mode = (w[1] >> 10) & 15;
        const bool handles = (w[1] >> 31) != 0;
        i = 2;
        if (r.type == Type::Close) {
            r.valid = true;
            return r;
        }
        if (handles) {
            const uint32_t h = w[i++];
            r.has_pid = h & 1;
            const uint32_t ncopy = (h >> 1) & 15, nmove = (h >> 5) & 15;
            if (r.has_pid) {
                r.pid = w[i] | (uint64_t{w[i + 1]} << 32);
                i += 2;
            }
            for (uint32_t k = 0; k < ncopy && i < 64; ++k) r.copy_handles.push_back(w[i++]);
            for (uint32_t k = 0; k < nmove && i < 64; ++k) r.move_handles.push_back(w[i++]);
        }
        for (uint32_t k = 0; k < nx && i + 1 < 64; ++k, i += 2) {
            const uint32_t d = w[i];
            Buffer bf;
            bf.extra = (d & 0x3F) | (((d >> 9) & 7) << 9);
            bf.address = w[i + 1] | (uint64_t((d >> 12) & 15) << 32) | (uint64_t((d >> 6) & 7) << 36);
            bf.size = d >> 16;
            r.x.push_back(bf);
        }
        auto abw = [&](uint32_t n, std::vector<Buffer>& out) {
            for (uint32_t k = 0; k < n && i + 2 < 64; ++k, i += 3) {
                const uint32_t f = w[i + 2];
                Buffer bf;
                bf.size = w[i] | (uint64_t((f >> 24) & 15) << 32);
                bf.address = w[i + 1] | (uint64_t((f >> 28) & 15) << 32) | (uint64_t((f >> 2) & 7) << 36);
                bf.extra = f & 3;
                out.push_back(bf);
            }
        };
        abw(na, r.a);
        abw(nb, r.b);
        abw(nw, r.w);
        const size_t raw_start = i;
        const size_t c_start = raw_start + data_words;
        size_t p = (i + 3) & ~size_t{3};
        if (domain && (r.type == Type::Request || r.type == Type::RequestWithContext)) {
            if (p + 4 > 64) return r;
            r.has_domain = true;
            r.domain_command = static_cast<DomainCommand>(w[p] & 0xFF);
            const uint32_t nobj = (w[p] >> 8) & 0xFF;
            const uint32_t payload_bytes = w[p] >> 16;
            r.object_id = w[p + 1];
            p += 4;
            if (r.domain_command == DomainCommand::CloseObject) {
                r.valid = true;
                return r;
            }
            const size_t obj_at = p + payload_bytes / 4;
            for (uint32_t k = 0; k < nobj && obj_at + k < 64; ++k) r.input_objects.push_back(w[obj_at + k]);
            if (payload_bytes < 16 || p + payload_bytes / 4 > 64) return r;
            if (w[p] != MagicIn) return r;
            r.command = w[p + 2];
            r.data.assign(msg + (p + 4) * 4, msg + p * 4 + payload_bytes);
        } else {
            if (p + 4 > 64) return r;
            if (w[p] != MagicIn) return r;
            r.command = w[p + 2];
            // The arguments run to the end of the raw data (minus the header and the alignment padding).
            const size_t end = std::min<size_t>(c_start, 64);
            if (end > p + 4) r.data.assign(msg + (p + 4) * 4, msg + end * 4);
        }
        if (r.c_mode >= 2) {
            const uint32_t nc = r.c_mode == 2 ? 1 : r.c_mode - 2;
            for (uint32_t k = 0; k < nc && c_start + 2 * k + 1 < 64; ++k) {
                const uint32_t lo = w[c_start + 2 * k], hi = w[c_start + 2 * k + 1];
                r.c.push_back({lo | (uint64_t(hi & 0xFFFF) << 32), hi >> 16, 0});
            }
        }
        r.valid = true;
        return r;
    }
};

/// One reply, written over the request.
struct Reply {
    uint32_t result = 0;
    std::vector<uint8_t> data; ///< values after the result
    std::vector<uint32_t> copy_handles, move_handles;
    std::vector<uint32_t> out_objects; ///< domain object ids (domain sessions only)

    /// Each value at its natural alignment (as the SDK reads them: a bool then a u32 puts the u32 at offset 4).
    template <typename T>
    void Push(const T& v) {
        const size_t at = (data.size() + alignof(T) - 1) / alignof(T) * alignof(T);
        data.resize(at + sizeof(T));
        std::memcpy(data.data() + at, &v, sizeof(T));
    }
    /// Pads the values to a multiple of `align` bytes (the SDK reads 8-byte values at aligned places).
    void Align(size_t align) { data.resize((data.size() + align - 1) / align * align); }

    /// Writes the message. `domain`: the request came with a domain header (the reply then carries one).
    void Write(uint8_t* msg, bool domain) const {
        uint32_t w[MessageSize / 4]{};
        const size_t value_words = (data.size() + 3) / 4;
        // Raw data: 16 bytes of alignment padding + [domain header] + "SFCO" header (16) + values + [object ids].
        const uint32_t raw_words = static_cast<uint32_t>(4 + (domain ? 4 + out_objects.size() : 0) + 4 + value_words);
        w[0] = 0;
        w[1] = raw_words;
        size_t i = 2;
        if (!copy_handles.empty() || !move_handles.empty()) {
            w[1] |= 1u << 31;
            w[i++] = static_cast<uint32_t>(copy_handles.size() << 1 | move_handles.size() << 5);
            for (const uint32_t h : copy_handles) w[i++] = h;
            for (const uint32_t h : move_handles) w[i++] = h;
        }
        i = (i + 3) & ~size_t{3};
        if (domain) {
            w[i] = static_cast<uint32_t>(out_objects.size());
            i += 4;
        }
        w[i] = MagicOut;
        w[i + 1] = 0;
        w[i + 2] = result;
        w[i + 3] = 0;
        i += 4;
        if (!data.empty()) std::memcpy(&w[i], data.data(), std::min(data.size(), (64 - i) * 4));
        i += value_words;
        if (domain)
            for (const uint32_t o : out_objects) w[i++] = o;
        std::memcpy(msg, w, MessageSize);
    }
};

/// Reads arguments in order, each at its natural alignment (as the SDK lays them out).
class Args {
public:
    explicit Args(const std::vector<uint8_t>& d) : data{d} {}
    template <typename T>
    T Pop() {
        pos = (pos + alignof(T) - 1) / alignof(T) * alignof(T);
        T v{};
        if (pos + sizeof(T) <= data.size()) std::memcpy(&v, data.data() + pos, sizeof(T));
        pos += sizeof(T);
        return v;
    }
    template <typename T>
    T PopRaw() { // packed structures: no alignment
        T v{};
        if (pos + sizeof(T) <= data.size()) std::memcpy(&v, data.data() + pos, sizeof(T));
        pos += sizeof(T);
        return v;
    }
    void Skip(size_t n) { pos += n; }

private:
    const std::vector<uint8_t>& data;
    size_t pos = 0;
};

} // namespace KartRuntime::Hipc
