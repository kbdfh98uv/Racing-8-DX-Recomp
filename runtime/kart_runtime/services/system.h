// SPDX-License-Identifier: GPL-3.0-or-later
// kart-recomp runtime: the small system services a game opens at boot (docs/NATIVE_ENGINE.md, "native services"): settings
// ("set"), performance mode ("apm"), parental controls ("pctl*"), play reports ("prepo:*"), friends ("friend:*"), the system
// log ("lm") and multimedia clock requests ("mm:u"). On a PC there is nothing behind most of them: the answers are the ones an
// unrestricted, offline console gives.
#pragma once

#include <algorithm>
#include <array>
#include <cstring>
#include <map>
#include <chrono>
#include <functional>
#include <memory>
#include <mutex>
#include <random>
#include <string>
#include <vector>

#include "../native_kernel.h"

namespace KartRuntime::Services {

struct SystemConfig {
    std::string language = "en-US"; ///< the console's language (a code from LanguageCodes)
    int region = 1;                  ///< 0 Japan, 1 USA, 2 Europe, 3 Australia, 4 HongKongTaiwanKorea, 5 China
    bool docked = true;              ///< operation mode (docked = the higher quality)
};

/// The console's language list, in its order ("set" GetAvailableLanguageCodes).
inline const std::vector<std::string>& LanguageCodes() {
    static const std::vector<std::string> codes{"ja", "en-US", "fr", "de", "it", "es", "zh-CN", "ko", "nl", "pt",
                                                "ru", "zh-TW", "en-GB", "fr-CA", "es-419", "zh-Hans", "zh-Hant", "pt-BR", "pl", "th"};
    return codes;
}
/// A language code as the console passes it: the characters in a u64, first character lowest.
inline uint64_t PackLanguage(const std::string& code) {
    uint64_t v = 0;
    std::memcpy(&v, code.data(), std::min<size_t>(code.size(), 8));
    return v;
}

inline std::shared_ptr<Service> MakeSettings(const SystemConfig& cfg) {
    auto s = std::make_shared<Service>("set");
    s->On(0, [cfg](Context& c) { c.Push<uint64_t>(PackLanguage(cfg.language)); }); // GetLanguageCode
    auto list = [](Context& c, size_t max) {
        std::vector<uint64_t> codes;
        for (const auto& l : LanguageCodes()) codes.push_back(PackLanguage(l));
        const size_t n = std::min({codes.size(), max, c.WriteBufferSize(0) / 8});
        c.WriteBuffer(codes.data(), n * 8, 0);
        c.Push<int32_t>(static_cast<int32_t>(n));
    };
    s->On(1, [list](Context& c) { list(c, 0xF); });  // GetAvailableLanguageCodes (pre-4.0 list size)
    s->On(5, [list](Context& c) { list(c, 0x40); }); // GetAvailableLanguageCodes2
    s->On(2, [](Context& c) { // MakeLanguageCode(index)
        const auto i = c.Pop<uint32_t>();
        if (i >= LanguageCodes().size()) return c.SetResult(105 | (625u << 9)); // set: out of range
        c.Push<uint64_t>(PackLanguage(LanguageCodes()[i]));
    });
    s->On(3, [](Context& c) { c.Push<int32_t>(0xF); });  // GetAvailableLanguageCodeCount
    s->On(6, [](Context& c) { c.Push<int32_t>(static_cast<int32_t>(LanguageCodes().size())); }); // ...Count2
    s->On(4, [cfg](Context& c) { c.Push<int32_t>(cfg.region); }); // GetRegionCode
    s->On(8, [](Context& c) { c.Push<int32_t>(0); });            // GetQuestFlag
    return s;
}

inline std::shared_ptr<Service> MakeApm(const char* name) {
    auto s = std::make_shared<Service>(name);
    auto session = [] {
        auto ss = std::make_shared<Service>("apm ISession");
        auto config = std::make_shared<std::map<uint32_t, uint32_t>>();
        ss->On(0, [config](Context& c) { // SetPerformanceConfiguration(mode, config)
            const auto mode = c.Pop<uint32_t>();
            (*config)[mode] = c.Pop<uint32_t>();
        });
        ss->On(1, [config](Context& c) { // GetPerformanceConfiguration(mode)
            const auto mode = c.Pop<uint32_t>();
            const auto it = config->find(mode);
            c.Push<uint32_t>(it != config->end() ? it->second : (mode == 1 ? 0x92220008u : 0x92220007u));
        });
        ss->Ok(2); // SetCpuOverclockEnabled
        return ss;
    };
    s->On(0, [session](Context& c) { c.PushInterface(session()); }); // OpenSession
    s->On(1, [](Context& c) { c.Push<uint32_t>(1); });             // GetPerformanceMode: boost (docked)
    s->On(6, [](Context& c) { c.Push<uint8_t>(0); });              // IsCpuOverclockEnabled
    return s;
}

inline std::shared_ptr<Service> MakeParentalControl(const char* name) {
    auto s = std::make_shared<Service>(name);
    auto service = [] {
        auto ps = std::make_shared<Service>("IParentalControlService");
        ps->Ok(1);                                                  // Initialize
        ps->Ok(1001);                                               // CheckFreeCommunicationPermission
        ps->Ok(1002);                                               // ConfirmLaunchApplicationPermission
        ps->Ok(1013);                                               // ConfirmStereoVisionPermission
        ps->Ok(1018);                                               // IsFreeCommunicationAvailable (result only: available)
        ps->On(1031, [](Context& c) { c.Push<uint8_t>(0); });     // IsRestrictionEnabled: no
        ps->Ok(1061);                                               // ConfirmStereoVisionRestrictionConfigurable
        ps->Ok(1064);                                               // ResetConfirmedStereoVisionPermission
        ps->On(1065, [](Context& c) { c.Push<uint8_t>(1); });     // IsStereoVisionPermitted: yes
        return ps;
    };
    s->On(0, [service](Context& c) { c.PushInterface(service()); }); // CreateService
    s->On(1, [service](Context& c) { c.PushInterface(service()); }); // CreateServiceWithoutInitialize
    return s;
}

/// Play reports: accepted and dropped (the console uploads them; this is an offline PC game).
inline std::shared_ptr<Service> MakePlayReport(const char* name) {
    auto s = std::make_shared<Service>(name);
    for (uint32_t cmd : {10100u, 10101u, 10102u, 10103u, 10104u, 10105u, 10106u, 10107u, 10200u, 10201u, 10300u, 10400u}) s->Ok(cmd);
    return s;
}

/// One friend for the game's friend list (Nextendo Network: the launcher's copy of the account's friends).
struct FriendEntry {
    uint64_t account_id = 0; ///< network service account id (Nextendo pid)
    std::string name;
    uint32_t status = 0;     ///< 0 offline, 1 online, 2 online play
    bool same_game = false;  ///< playing this game
    bool favorite = false;
};
using FriendSource = std::function<std::vector<FriendEntry>()>;

/// The game's friend record (nn::friends::Friend, 0x200 bytes; layout read from the SDK's accessors): 0x00 user, 0x10 account id,
/// 0x18 nickname, 0x40 presence (0x50 last update time, 0x58 status, 0x5C same presence group, 0x60 app fields), 0x120 favorite,
/// 0x121 new, 0x128 valid.
inline std::array<uint8_t, 0x200> FriendRecord(const FriendEntry& e, const std::array<uint8_t, 16>& user, uint64_t now) {
    std::array<uint8_t, 0x200> r{};
    std::memcpy(r.data(), user.data(), 16);
    std::memcpy(r.data() + 0x10, &e.account_id, 8);
    std::memcpy(r.data() + 0x18, e.name.data(), std::min<size_t>(e.name.size(), 0x20));
    std::memcpy(r.data() + 0x40 + 0x10, &now, 8);
    std::memcpy(r.data() + 0x40 + 0x18, &e.status, 4);
    r[0x40 + 0x1C] = e.same_game ? 1 : 0;
    r[0x120] = e.favorite ? 1 : 0;
    r[0x128] = 1;
    return r;
}

inline std::shared_ptr<Service> MakeFriends(const char* name, FriendSource source = {}) {
    auto s = std::make_shared<Service>(name);
    s->On(0, [source](Context& c) { // CreateFriendService
        auto f = std::make_shared<Service>("IFriendService");
        const auto list = [source] { return source ? source() : std::vector<FriendEntry>{}; };
        const auto now = [] {
            return static_cast<uint64_t>(std::chrono::duration_cast<std::chrono::seconds>(std::chrono::system_clock::now().time_since_epoch()).count());
        };
        // in: offset, user, filter, pid
        f->On(10100, [list](Context& fc) { // GetFriendListIds -> count; buffer of account ids
            const uint32_t offset = fc.Pop<uint32_t>();
            const auto all = list();
            std::vector<uint64_t> ids;
            for (size_t i = offset; i < all.size() && ids.size() < fc.WriteBufferSize(0) / 8; ++i) ids.push_back(all[i].account_id);
            if (!ids.empty()) fc.WriteBuffer(ids.data(), ids.size() * 8, 0);
            fc.Push<int32_t>(static_cast<int32_t>(ids.size()));
        });
        f->On(10101, [list, now](Context& fc) { // GetFriendList -> count; buffer of friend records
            const uint32_t offset = fc.Pop<uint32_t>();
            std::array<uint8_t, 16> user{};
            const uint64_t lo = fc.Pop<uint64_t>(), hi = fc.Pop<uint64_t>();
            std::memcpy(user.data(), &lo, 8);
            std::memcpy(user.data() + 8, &hi, 8);
            const auto all = list();
            std::vector<uint8_t> out;
            const size_t room = fc.WriteBufferSize(0) / 0x200;
            int32_t n = 0;
            for (size_t i = offset; i < all.size() && static_cast<size_t>(n) < room; ++i, ++n) {
                const auto rec = FriendRecord(all[i], user, now());
                out.insert(out.end(), rec.begin(), rec.end());
            }
            if (!out.empty()) fc.WriteBuffer(out.data(), out.size(), 0);
            fc.Push<int32_t>(n);
        });
        f->On(10102, [list, now](Context& fc) { // UpdateFriendInfo(user, pid; account ids) -> the matching records
            std::array<uint8_t, 16> user{};
            const uint64_t lo = fc.Pop<uint64_t>(), hi = fc.Pop<uint64_t>();
            std::memcpy(user.data(), &lo, 8);
            std::memcpy(user.data() + 8, &hi, 8);
            const auto in = fc.ReadBuffer(0);
            const auto all = list();
            std::vector<uint8_t> out;
            for (size_t i = 0; i + 8 <= in.size() && out.size() + 0x200 <= fc.WriteBufferSize(0); i += 8) {
                uint64_t id;
                std::memcpy(&id, in.data() + i, 8);
                FriendEntry e;
                e.account_id = id;
                for (const auto& a : all)
                    if (a.account_id == id) e = a;
                auto rec = FriendRecord(e, user, now());
                if (e.name.empty()) rec[0x128] = 0; // not a friend (any more)
                out.insert(out.end(), rec.begin(), rec.end());
            }
            if (!out.empty()) fc.WriteBuffer(out.data(), out.size(), 0);
        });
        f->Ok(10600); // DeclareOpenOnlinePlaySession
        f->Ok(10601); // DeclareCloseOnlinePlaySession
        f->Ok(10610); // UpdateUserPresence (Nextendo presence is posted by the launcher side)
        f->Ok(10700); // GetPlayHistoryRegistrationKey(local play, user) -> key buffer (left as the game passed it)
        f->Ok(10701); // GetPlayHistoryRegistrationKeyWithNetworkServiceAccountId
        f->Ok(10702); // AddPlayHistory
        c.PushInterface(f);
    });
    s->On(1, [](Context& c) { c.PushInterface(std::make_shared<Service>("INotificationService")); }); // CreateNotificationService
    s->Ok(2); // CreateDaemonSuspendSessionService
    return s;
}

/// The network interface service ("nifm:u", "nifm:a", "nifm:s"). The game's online mode needs Nintendo's servers, which a
/// recompiled game cannot use, so internet requests are refused at once with the console's "network communication disabled"
/// result: the game shows its "can't connect" message and goes back to the main menu. (Without the service the game asked the
/// service manager for it, got "not registered" and froze on its communication-error screen.) Playing together over the internet
/// is the game's Wireless Play over a multiplayer room, which does not go through this service.
/// "nfp:user" (amiibo) on a console with no NFC reader: the game opens it for its amiibo screen and stops when nothing answers. Starting
/// works, no device is ever listed (2115-0064), so the game says it needs a controller that can read amiibo.
inline std::shared_ptr<Service> MakeAmiibo(NativeKernel& kernel, const char* name) {
    constexpr uint32_t DeviceNotFound = 115 | (64u << 9); // 2115-0064
    auto s = std::make_shared<Service>(name);
    s->On(0, [&kernel, DeviceNotFound](Context& c) { // CreateUserInterface -> IUser
        struct State {
            uint32_t state = 0; // NonInitialized / Initialized
            std::shared_ptr<Event> availability;
        };
        auto st = std::make_shared<State>();
        st->availability = std::make_shared<Event>(kernel, "nfp availability");
        auto u = std::make_shared<Service>("nfp IUser");
        u->On(0, [st](Context&) { st->state = 1; }); // Initialize
        u->On(1, [st](Context&) { st->state = 0; }); // Finalize
        u->On(2, [DeviceNotFound](Context& c2) {     // ListDevices -> handles, count
            c2.Push<int32_t>(0);
            c2.SetResult(DeviceNotFound);
        });
        for (const uint32_t cmd : {3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 21, 22, 24}) // all need a device
            u->On(cmd, [DeviceNotFound](Context& c2) { c2.SetResult(DeviceNotFound); });
        u->On(19, [st](Context& c2) { c2.Push<uint32_t>(st->state); }); // GetState
        u->On(20, [](Context& c2) { c2.Push<uint32_t>(6); });           // GetDeviceState: Finalized
        u->On(23, [st](Context& c2) { c2.PushCopyObject(st->availability); }); // AttachAvailabilityChangeEvent
        c.PushInterface(u);
    });
    return s;
}

/// Nextendo Network mode (docs/NEXTENDO.md in the repository): the network is "there", so the game's Online Play reaches the
/// replacement servers (the name lookups send Nintendo's names to them). `ip` / `mask` / `gateway`: the PC's own network.
struct NetworkOnline {
    bool on = false;
    std::array<uint8_t, 4> ip{}, mask{}, gateway{};
};

inline std::shared_ptr<Service> MakeNetwork(NativeKernel& kernel, const char* name, NetworkOnline online = {}) {
    constexpr uint32_t PendingConnection = 110 | (111u << 9);           // 2110-0111
    constexpr uint32_t CommunicationDisabled = 110 | (1111u << 9);      // 2110-1111
    const auto request = [&kernel, CommunicationDisabled, online](Context& c) { // CreateRequest(requirement preset) -> IRequest
        struct State {
            uint32_t state = 1; // NotSubmitted / Invalid
            bool submitted = false;
            std::shared_ptr<Event> e1, e2;
        };
        auto st = std::make_shared<State>();
        st->e1 = std::make_shared<Event>(kernel, "nifm request");
        st->e2 = std::make_shared<Event>(kernel, "nifm request 2");
        auto r = std::make_shared<Service>("IRequest");
        // The console's sequence for a network that is not there (as suyu answers it with no connection): Submit puts the request
        // on hold; the first GetResult says "pending" and turns it invalid (state 1, events signalled); GetResult then gives the
        // final error. Refusing it straight from Submit made the SDK abort in GetRequestState (2001-0114).
        const auto update = [st](uint32_t state) {
            st->state = state;
            st->e1->Signal();
            st->e2->Signal();
        };
        r->On(0, [st](Context& c2) { c2.Push<uint32_t>(st->state); }); // GetRequestState
        r->On(1, [st, update, CommunicationDisabled, online](Context& c2) { // GetResult
            if (online.on) { // connected: the request is accepted
                if (st->state != 3) update(3);
                return;
            }
            if (st->state == 2) { // on hold: decided now - no connection
                update(1);
                return c2.SetResult(110 | (111u << 9)); // pending connection (2110-0111)
            }
            if (st->state == 3) return; // accepted (never here)
            c2.SetResult(CommunicationDisabled);
        });
        r->On(2, [st](Context& c2) { // GetSystemEventReadableHandles
            c2.PushCopyObject(st->e1);
            c2.PushCopyObject(st->e2);
        });
        r->Ok(3); // Cancel
        r->On(4, [st, update, online](Context&) { // Submit
            if (!st->submitted || st->state == 1) {
                st->submitted = true;
                update(online.on ? 3 : 2); // accepted (online) / on hold
            }
        });
        for (uint32_t cmd : {6u, 9u, 10u, 11u, 12u, 13u, 14u, 15u, 16u, 17u, 23u}) r->Ok(cmd); // requirement setters
        r->On(21, [](Context& c2) { // GetAppletInfo: no applet to show
            std::vector<uint8_t> zero(c2.WriteBufferSize(0));
            if (!zero.empty()) c2.WriteBuffer(zero.data(), zero.size(), 0);
            c2.Push<uint32_t>(0);
            c2.Push<uint32_t>(0);
            c2.Push<uint32_t>(0);
        });
        c.PushInterface(r);
    };
    // nn::nifm::IpAddressSetting (automatic, address, mask, gateway) + DnsSetting (automatic, 1.1.1.1, 1.0.0.1): 0x16 bytes.
    const auto ip_config = [online]() {
        std::array<uint8_t, 0x16> b{};
        b[0] = 1;
        std::memcpy(&b[1], online.ip.data(), 4);
        std::memcpy(&b[5], online.mask.data(), 4);
        std::memcpy(&b[9], online.gateway.data(), 4);
        b[0xD] = 1;
        const uint8_t dns[8] = {1, 1, 1, 1, 1, 0, 0, 1};
        std::memcpy(&b[0xE], dns, 8);
        return b;
    };
    const auto general = [request, PendingConnection, CommunicationDisabled, online, ip_config]() {
        auto g = std::make_shared<Service>("IGeneralService");
        g->On(1, [](Context& c) { c.Push<uint64_t>(1); }); // GetClientId (non-zero)
        g->On(2, [](Context& c) {                          // CreateScanRequest: scans find nothing
            auto scan = std::make_shared<Service>("IScanRequest");
            scan->Ok(0);                                                       // Submit
            scan->On(1, [](Context& c2) { c2.Push<uint8_t>(0); });             // IsProcessing
            scan->Ok(2);                                                       // GetResult
            c.PushInterface(scan);
        });
        g->On(4, request);
        g->On(5, [CommunicationDisabled](Context& c) { c.SetResult(CommunicationDisabled); }); // GetCurrentNetworkProfile
        g->On(12, [CommunicationDisabled](Context& c) { c.SetResult(CommunicationDisabled); }); // GetCurrentIpAddress
        g->On(17, [](Context& c) { c.Push<uint8_t>(1); }); // IsWirelessCommunicationEnabled (local wireless works)
        if (online.on) {
            g->On(5, [ip_config](Context& c) { // GetCurrentNetworkProfile -> nn::nifm::detail::sf::NetworkProfileData (0x17C)
                std::vector<uint8_t> p(0x17C, 0);
                const auto cfg = ip_config();
                std::memcpy(p.data(), cfg.data(), cfg.size()); // IpSettingData starts with these; proxy off, mtu 0 (default)
                p[0xC2] = 1;                                  // uuid (any non-zero)
                std::memcpy(&p[0xD2], "Ethernet", 8);         // network name
                p[0x112] = 0;                                 // profile type: user
                p[0x113] = 2;                                 // interface: Ethernet
                p[0x114] = 1;                                 // auto connect
                c.WriteBuffer(p.data(), std::min(p.size(), c.WriteBufferSize(0)), 0);
            });
            g->On(12, [online](Context& c) { c.Push(online.ip); }); // GetCurrentIpAddress
            g->On(15, [ip_config](Context& c) { c.Push(ip_config()); }); // GetCurrentIpConfigInfo
            g->On(18, [](Context& c) { c.Push(std::array<uint8_t, 3>{2, 3, 4}); }); // GetInternetConnectionStatus: Ethernet, 3 bars, Connected
            g->On(20, [](Context& c) { c.Push<uint8_t>(1); }); // IsEthernetCommunicationEnabled
            g->On(21, [](Context& c) { c.Push<uint8_t>(1); }); // IsAnyInternetRequestAccepted
            g->On(22, [](Context& c) { c.Push<uint8_t>(1); }); // IsAnyForegroundRequestAccepted
            return g;
        }
        g->On(18, [CommunicationDisabled](Context& c) { c.SetResult(CommunicationDisabled); }); // GetInternetConnectionStatus
        g->On(20, [](Context& c) { c.Push<uint8_t>(0); }); // IsEthernetCommunicationEnabled
        g->On(21, [](Context& c) { c.Push<uint8_t>(0); }); // IsAnyInternetRequestAccepted
        g->On(22, [](Context& c) { c.Push<uint8_t>(0); }); // IsAnyForegroundRequestAccepted
        (void)PendingConnection;
        return g;
    };
    auto s = std::make_shared<Service>(name);
    s->On(4, [general](Context& c) { c.PushInterface(general()); }); // CreateGeneralServiceOld
    s->On(5, [general](Context& c) { c.PushInterface(general()); }); // CreateGeneralService(pid)
    return s;
}

/// The secure random number service ("csrng"): GenerateRandomBytes fills the output buffer from the host's random source.
inline std::shared_ptr<Service> MakeRandom() {
    auto s = std::make_shared<Service>("csrng");
    s->On(0, [](Context& c) {
        static std::mutex m;
        static std::random_device device;
        std::vector<uint8_t> out(c.WriteBufferSize(0));
        {
            std::scoped_lock lk{m};
            for (size_t i = 0; i < out.size(); i += 4) {
                const uint32_t v = device();
                std::memcpy(out.data() + i, &v, std::min<size_t>(4, out.size() - i));
            }
        }
        c.WriteBuffer(out.data(), out.size(), 0);
    });
    return s;
}

/// The system log: the game's log lines are dropped (the engine has its own log).
inline std::shared_ptr<Service> MakeLog() {
    auto s = std::make_shared<Service>("lm");
    s->On(0, [](Context& c) { // OpenLogger
        auto logger = std::make_shared<Service>("ILogger");
        logger->Ok(0); // Log
        logger->Ok(1); // SetDestination
        c.PushInterface(logger);
    });
    return s;
}

/// Multimedia clock requests: remembered and answered back (the host sets its own clocks).
inline std::shared_ptr<Service> MakeMultimedia() {
    struct State {
        std::mutex m;
        uint32_t next = 1;
        std::map<uint32_t, uint32_t> min; ///< by request id
        std::map<uint32_t, uint32_t> old; ///< by module (the old commands)
    };
    auto st = std::make_shared<State>();
    auto s = std::make_shared<Service>("mm:u");
    s->Ok(0); // InitializeOld
    s->Ok(1); // FinalizeOld
    s->On(2, [st](Context& c) { // SetAndWaitOld(module, min, max)
        const auto module = c.Pop<uint32_t>();
        std::scoped_lock lk{st->m};
        st->old[module] = c.Pop<uint32_t>();
    });
    s->On(3, [st](Context& c) { // GetOld(module)
        const auto module = c.Pop<uint32_t>();
        std::scoped_lock lk{st->m};
        c.Push<uint32_t>(st->old.contains(module) ? st->old[module] : 0);
    });
    s->On(4, [st](Context& c) { // Initialize(module, priority, clear mode) -> id
        std::scoped_lock lk{st->m};
        const uint32_t id = st->next++;
        st->min[id] = 0;
        c.Push<uint32_t>(id);
    });
    s->On(5, [st](Context& c) { // Finalize(id)
        const auto id = c.Pop<uint32_t>();
        std::scoped_lock lk{st->m};
        st->min.erase(id);
    });
    s->On(6, [st](Context& c) { // SetAndWait(id, min, max)
        const auto id = c.Pop<uint32_t>();
        const auto min = c.Pop<uint32_t>();
        std::scoped_lock lk{st->m};
        if (st->min.contains(id)) st->min[id] = min;
    });
    s->On(7, [st](Context& c) { // Get(id)
        const auto id = c.Pop<uint32_t>();
        std::scoped_lock lk{st->m};
        c.Push<uint32_t>(st->min.contains(id) ? st->min[id] : 0);
    });
    return s;
}

} // namespace KartRuntime::Services
