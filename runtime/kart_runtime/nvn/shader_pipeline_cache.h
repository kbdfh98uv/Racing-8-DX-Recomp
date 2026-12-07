// SPDX-License-Identifier: GPL-3.0-or-later
// kart_runtime/nvn: bounded persistent SPIR-V shader cache under the 128 MiB Intel N100 budget (Phase 14 component 14).
//
// Accounts for both SPIR-V payload bytes and per-entry metadata overhead, rejects duplicate keys on Deserialize,
// and preserves the previous cache state on any deserialization failure.
// Standard library only (tests: tests/test_nvn_swapchain_cache.cpp).
#pragma once

#include <cstdint>
#include <cstring>
#include <list>
#include <mutex>
#include <optional>
#include <unordered_map>
#include <unordered_set>
#include <vector>

#include "maxwell_shader_ir.h"
#include "spirv_translator.h"

namespace KartRuntime::Nvn {

struct ShaderCacheKey {
    uint64_t code_hash = 0;
    ShaderStage stage = ShaderStage::Vertex;

    bool operator==(const ShaderCacheKey&) const = default;
};

struct ShaderCacheKeyHash {
    size_t operator()(const ShaderCacheKey& k) const noexcept {
        return static_cast<size_t>(k.code_hash ^ (static_cast<uint64_t>(k.stage) * 0x9E3779B97F4A7C15ull));
    }
};

/// Bounded LRU SPIR-V shader cache with deterministic binary serialization and checksum verification.
class PersistentShaderCache {
public:
    static constexpr uint32_t Magic = 0x4350534Bu; // "KSPC"
    static constexpr uint32_t FormatVersion = 2;
    static constexpr uint64_t DefaultMaxBytes = 128ull * 1024 * 1024; // 128 MiB N100 budget
    static constexpr uint64_t EntryOverheadBytes = 96; // std::list node + unordered_map node + vector header

    explicit PersistentShaderCache(uint64_t max_bytes_ = DefaultMaxBytes)
        : max_bytes{max_bytes_} {}

    static uint64_t HashCode(const uint64_t* words, size_t count) {
        uint64_t h = 14695981039346656037ull;
        for (size_t i = 0; i < count; ++i) {
            h ^= words[i];
            h *= 1099511628211ull;
        }
        return h;
    }

    static uint64_t EntryFootprint(size_t word_count) {
        return static_cast<uint64_t>(word_count) * sizeof(uint32_t) + EntryOverheadBytes;
    }

    GpuResult Put(const ShaderCacheKey& key, std::vector<uint32_t> spirv_words) {
        if (!ValidateSpirvModule(spirv_words)) return GpuResult::InvalidArgument;
        const uint64_t entry_bytes = EntryFootprint(spirv_words.size());
        if (entry_bytes > max_bytes) return GpuResult::OutOfMemory;

        std::scoped_lock lk{mutex};
        if (const auto it = entries.find(key); it != entries.end()) {
            used_bytes -= EntryFootprint(it->second.words.size());
            lru.erase(it->second.lru_it);
            entries.erase(it);
        }

        while (used_bytes + entry_bytes > max_bytes && !lru.empty()) {
            const ShaderCacheKey victim = lru.back();
            lru.pop_back();
            const auto vit = entries.find(victim);
            if (vit != entries.end()) {
                used_bytes -= EntryFootprint(vit->second.words.size());
                entries.erase(vit);
            }
        }
        if (used_bytes + entry_bytes > max_bytes) return GpuResult::OutOfMemory;

        lru.push_front(key);
        entries.emplace(key, Entry{std::move(spirv_words), lru.begin()});
        used_bytes += entry_bytes;
        return GpuResult::Success;
    }

    std::optional<std::vector<uint32_t>> Get(const ShaderCacheKey& key) {
        std::scoped_lock lk{mutex};
        const auto it = entries.find(key);
        if (it == entries.end()) return std::nullopt;
        lru.splice(lru.begin(), lru, it->second.lru_it);
        return it->second.words;
    }

    /// Serializes cache entries with a trailing FNV-1a 64-bit integrity checksum.
    std::vector<uint8_t> Serialize() const {
        std::scoped_lock lk{mutex};
        size_t total_size = 12 + 8; // header + trailing checksum
        for (const auto& k : lru) {
            total_size += 16 + entries.at(k).words.size() * sizeof(uint32_t);
        }
        std::vector<uint8_t> out;
        out.reserve(total_size);
        auto push_u32 = [&](uint32_t v) {
            const size_t at = out.size();
            out.resize(at + 4);
            std::memcpy(out.data() + at, &v, 4);
        };
        auto push_u64 = [&](uint64_t v) {
            const size_t at = out.size();
            out.resize(at + 8);
            std::memcpy(out.data() + at, &v, 8);
        };

        push_u32(Magic);
        push_u32(FormatVersion);
        push_u32(static_cast<uint32_t>(entries.size()));

        for (const auto& k : lru) {
            const auto& e = entries.at(k);
            push_u64(k.code_hash);
            push_u32(static_cast<uint32_t>(k.stage));
            push_u32(static_cast<uint32_t>(e.words.size()));
            const size_t byte_len = e.words.size() * sizeof(uint32_t);
            const size_t at = out.size();
            out.resize(at + byte_len);
            std::memcpy(out.data() + at, e.words.data(), byte_len);
        }

        const uint64_t checksum = Checksum(out.data(), out.size());
        push_u64(checksum);
        return out;
    }

    /// Deserializes and validates checksum, uniqueness, SPIR-V structure, and max_bytes cap.
    /// Fail-closed: preserves the previous cache on any error.
    GpuResult Deserialize(const uint8_t* data, size_t size) {
        if (!data || size < 20) return GpuResult::InvalidArgument;
        const size_t payload_size = size - 8;
        uint64_t stored_sum = 0;
        std::memcpy(&stored_sum, data + payload_size, 8);
        if (stored_sum != Checksum(data, payload_size)) return GpuResult::InvalidArgument;

        size_t pos = 0;
        auto pop_u32 = [&](uint32_t& v) -> bool {
            if (pos + 4 > payload_size) return false;
            std::memcpy(&v, data + pos, 4);
            pos += 4;
            return true;
        };
        auto pop_u64 = [&](uint64_t& v) -> bool {
            if (pos + 8 > payload_size) return false;
            std::memcpy(&v, data + pos, 8);
            pos += 8;
            return true;
        };

        uint32_t magic = 0, version = 0, count = 0;
        if (!pop_u32(magic) || !pop_u32(version) || !pop_u32(count)) return GpuResult::InvalidArgument;
        if (magic != Magic || version != FormatVersion) return GpuResult::InvalidArgument;

        std::vector<std::pair<ShaderCacheKey, std::vector<uint32_t>>> loaded;
        std::unordered_set<ShaderCacheKey, ShaderCacheKeyHash> seen_keys;
        uint64_t total_loaded_bytes = 0;

        for (uint32_t i = 0; i < count; ++i) {
            uint64_t hash = 0;
            uint32_t stage_raw = 0, word_count = 0;
            if (!pop_u64(hash) || !pop_u32(stage_raw) || !pop_u32(word_count)) return GpuResult::InvalidArgument;
            if (stage_raw > static_cast<uint32_t>(ShaderStage::TessEval)) return GpuResult::InvalidArgument;
            if (word_count == 0 || word_count > SpirvTranslator::MaxSpirvWords) return GpuResult::InvalidArgument;

            const ShaderCacheKey key{hash, static_cast<ShaderStage>(stage_raw)};
            if (!seen_keys.insert(key).second) return GpuResult::InvalidArgument; // reject duplicate keys

            const uint64_t byte_len = static_cast<uint64_t>(word_count) * sizeof(uint32_t);
            if (byte_len > payload_size - pos) return GpuResult::InvalidArgument;

            std::vector<uint32_t> words(word_count);
            std::memcpy(words.data(), data + pos, byte_len);
            pos += byte_len;
            if (!ValidateSpirvModule(words)) return GpuResult::InvalidArgument;

            const uint64_t footprint = EntryFootprint(word_count);
            if (footprint > max_bytes - total_loaded_bytes) return GpuResult::OutOfMemory;
            total_loaded_bytes += footprint;
            loaded.emplace_back(key, std::move(words));
        }
        if (pos != payload_size) return GpuResult::InvalidArgument;

        std::scoped_lock lk{mutex};
        entries.clear();
        lru.clear();
        used_bytes = 0;
        for (auto it = loaded.rbegin(); it != loaded.rend(); ++it) {
            lru.push_front(it->first);
            used_bytes += EntryFootprint(it->second.size());
            entries.emplace(it->first, Entry{std::move(it->second), lru.begin()});
        }
        return GpuResult::Success;
    }

    uint64_t UsedBytes() const {
        std::scoped_lock lk{mutex};
        return used_bytes;
    }

    size_t EntryCount() const {
        std::scoped_lock lk{mutex};
        return entries.size();
    }

    void Clear() {
        std::scoped_lock lk{mutex};
        entries.clear();
        lru.clear();
        used_bytes = 0;
    }

private:
    struct Entry {
        std::vector<uint32_t> words;
        std::list<ShaderCacheKey>::iterator lru_it;
    };

    static uint64_t Checksum(const uint8_t* data, size_t len) {
        uint64_t h = 14695981039346656037ull;
        for (size_t i = 0; i < len; ++i) {
            h ^= data[i];
            h *= 1099511628211ull;
        }
        return h;
    }

    const uint64_t max_bytes;
    mutable std::mutex mutex;
    std::list<ShaderCacheKey> lru;
    std::unordered_map<ShaderCacheKey, Entry, ShaderCacheKeyHash> entries;
    uint64_t used_bytes = 0;
};

} // namespace KartRuntime::Nvn
