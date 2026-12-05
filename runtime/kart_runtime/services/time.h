// SPDX-License-Identifier: GPL-3.0-or-later
// kart-recomp runtime: the clock services ("time:u", "time:a", "time:s") on the host clock (docs/NATIVE_ENGINE.md, "native services").
//
// The console has a steady clock (seconds since an arbitrary start, with a source id that changes when the clock is reset), and
// system clocks that are the steady clock plus an offset ("context"). Here the steady clock is the host's monotonic clock since
// the runtime started, the system clocks are the host's wall clock, and time zone conversion is the host's local time zone.
#pragma once

#include <algorithm>
#include <array>
#include <chrono>
#include <cstring>
#include <ctime>
#include <memory>

#include "../native_kernel.h"

namespace KartRuntime::Services {

class Time {
public:
    struct SteadyClockTimePoint {
        int64_t time_point; ///< seconds
        std::array<uint8_t, 16> source_id;
    };
    struct SystemClockContext {
        int64_t offset;
        SteadyClockTimePoint steady;
    };
    struct CalendarTime {
        int16_t year;
        int8_t month, day, hour, minute, second, pad;
    };
    struct CalendarAdditionalInfo {
        int32_t day_of_week, day_of_year;
        char name[8];
        int32_t is_dst, ut_offset;
    };
    static_assert(sizeof(SystemClockContext) == 0x20 && sizeof(CalendarTime) == 8 && sizeof(CalendarAdditionalInfo) == 0x18);
    static constexpr uint32_t ResultClockMismatch = 116 | (102u << 9);
    static constexpr uint32_t ResultOutOfRange = 116 | (902u << 9);

    Time() : start{std::chrono::steady_clock::now()} {
        // A source id per run, as the console makes one per boot.
        const uint64_t seed = static_cast<uint64_t>(std::chrono::system_clock::now().time_since_epoch().count());
        for (int i = 0; i < 16; ++i) source_id[i] = static_cast<uint8_t>((seed >> ((i % 8) * 8)) ^ (0x5Bu * i));
    }

    int64_t SteadySeconds() const {
        return std::chrono::duration_cast<std::chrono::seconds>(std::chrono::steady_clock::now() - start).count();
    }
    static int64_t Posix() { return static_cast<int64_t>(std::time(nullptr)); }
    SteadyClockTimePoint SteadyNow() const { return {SteadySeconds(), source_id}; }
    SystemClockContext ClockContext() const {
        const SteadyClockTimePoint now = SteadyNow();
        return {Posix() - now.time_point, now};
    }

    /// Local calendar time of a POSIX time (the device's own time zone = the host's).
    static bool ToCalendar(int64_t posix, CalendarTime& out, CalendarAdditionalInfo& info) {
        const std::time_t t = static_cast<std::time_t>(posix);
        std::tm tm{};
#ifdef _WIN32
        if (localtime_s(&tm, &t) != 0) return false;
#else
        if (!localtime_r(&t, &tm)) return false;
#endif
        out = {static_cast<int16_t>(tm.tm_year + 1900), static_cast<int8_t>(tm.tm_mon + 1), static_cast<int8_t>(tm.tm_mday),
               static_cast<int8_t>(tm.tm_hour), static_cast<int8_t>(tm.tm_min), static_cast<int8_t>(tm.tm_sec), 0};
        info = {};
        info.day_of_week = tm.tm_wday;
        info.day_of_year = tm.tm_yday;
#ifdef _WIN32
        // The CRT's struct tm has no zone name or offset: take them from the CRT's time zone (seconds west of UTC, DST bias).
        {
            char zone[64]{};
            size_t n = 0;
            if (_get_tzname(&n, zone, sizeof(zone), tm.tm_isdst > 0 ? 1 : 0) == 0 && n > 0) {
                std::memcpy(info.name, zone, std::min<size_t>(std::strlen(zone), sizeof(info.name)));
            }
            long west = 0, dst_bias = 0;
            _get_timezone(&west);
            _get_dstbias(&dst_bias);
            info.is_dst = tm.tm_isdst > 0;
            info.ut_offset = static_cast<int32_t>(-west - (info.is_dst ? dst_bias : 0));
        }
#else
        if (tm.tm_zone) std::memcpy(info.name, tm.tm_zone, std::min(std::strlen(tm.tm_zone), sizeof(info.name)));
        info.is_dst = tm.tm_isdst > 0;
        info.ut_offset = static_cast<int32_t>(tm.tm_gmtoff);
#endif
        return true;
    }

    std::shared_ptr<Service> SystemClock(const char* name) {
        auto s = std::make_shared<Service>(name);
        s->serialize = false;
        s->On(0, [](Context& c) { c.Push<int64_t>(Posix()); }); // GetCurrentTime
        s->Ok(1);                                                   // SetCurrentTime (ignored: the host owns the clock)
        s->On(2, [this](Context& c) { c.Push(ClockContext()); });       // GetSystemClockContext
        s->Ok(3);                                                   // SetSystemClockContext
        return s;
    }
    std::shared_ptr<Service> SteadyClock() {
        auto s = std::make_shared<Service>("ISteadyClock");
        s->serialize = false;
        s->On(0, [this](Context& c) { c.Push(SteadyNow()); });                // GetCurrentTimePoint
        s->On(2, [](Context& c) { c.Push<int64_t>(0); });                      // GetTestOffset
        s->On(100, [](Context& c) { c.Push<int64_t>(Posix()); });              // GetRtcValue
        s->On(101, [](Context& c) { c.Push<uint8_t>(0); });                    // IsRtcResetDetected
        s->On(102, [](Context& c) { c.Push<uint32_t>(0); });                   // GetSetupResultValue
        s->On(200, [](Context& c) { c.Push<int64_t>(0); });                    // GetInternalOffset
        return s;
    }
    std::shared_ptr<Service> TimeZone() {
        auto s = std::make_shared<Service>("ITimeZoneService");
        s->serialize = false;
        s->On(0, [](Context& c) { // GetDeviceLocationName
            std::array<char, 0x24> name{};
            std::strncpy(name.data(), "UTC", name.size());
            if (const char* tz = std::getenv("TZ"); tz && *tz) std::strncpy(name.data(), tz[0] == ':' ? tz + 1 : tz, name.size() - 1);
            c.Push(name);
        });
        s->On(101, [](Context& c) { // ToCalendarTimeWithMyRule
            CalendarTime t{};
            CalendarAdditionalInfo i{};
            if (!ToCalendar(c.Pop<int64_t>(), t, i)) return c.SetResult(ResultOutOfRange);
            c.Push(t);
            c.Push(i);
        });
        s->On(100, [](Context& c) { // ToCalendarTime (with a rule from LoadTimeZoneRule): the device's zone
            CalendarTime t{};
            CalendarAdditionalInfo i{};
            if (!ToCalendar(c.Pop<int64_t>(), t, i)) return c.SetResult(ResultOutOfRange);
            c.Push(t);
            c.Push(i);
        });
        s->On(202, [](Context& c) { // ToPosixTimeWithMyRule: calendar time -> one POSIX time
            const auto t = c.Pop<CalendarTime>();
            std::tm tm{};
            tm.tm_year = t.year - 1900;
            tm.tm_mon = t.month - 1;
            tm.tm_mday = t.day;
            tm.tm_hour = t.hour;
            tm.tm_min = t.minute;
            tm.tm_sec = t.second;
            tm.tm_isdst = -1;
            const int64_t p = static_cast<int64_t>(std::mktime(&tm));
            c.WriteBuffer(&p, sizeof(p), 0);
            c.Push<uint32_t>(1);
        });
        return s;
    }
    std::shared_ptr<Service> Static(const char* name) {
        auto s = std::make_shared<Service>(name);
        s->serialize = false;
        s->On(0, [this](Context& c) { c.PushInterface(SystemClock("ISystemClock")); });  // GetStandardUserSystemClock
        s->On(1, [this](Context& c) { c.PushInterface(SystemClock("ISystemClock")); });  // GetStandardNetworkSystemClock
        s->On(2, [this](Context& c) { c.PushInterface(SteadyClock()); });                // GetStandardSteadyClock
        s->On(3, [this](Context& c) { c.PushInterface(TimeZone()); });                   // GetTimeZoneService
        s->On(4, [this](Context& c) { c.PushInterface(SystemClock("ISystemClock")); });  // GetStandardLocalSystemClock
        s->On(5, [this](Context& c) { c.PushInterface(SystemClock("ISystemClock")); });  // GetEphemeralNetworkSystemClock
        s->On(100, [](Context& c) { c.Push<uint8_t>(1); });                              // IsStandardUserSystemClockAutomaticCorrectionEnabled
        s->Ok(101);
        s->On(300, [this](Context& c) { // CalculateMonotonicSystemClockBaseTimePoint
            const auto ctx = c.Pop<SystemClockContext>();
            if (ctx.steady.source_id != source_id) return c.SetResult(ResultClockMismatch);
            c.Push<int64_t>(ctx.offset); // the system clock's time when the steady clock (= monotonic time) was 0
        });
        return s;
    }

    std::array<uint8_t, 16> source_id{};

private:
    std::chrono::steady_clock::time_point start;
};

} // namespace KartRuntime::Services
