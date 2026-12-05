// Canonical fixed-point quantity (M11.4 §5/§6) — the native C++ mirror of
// cengine/quantity.py. A quantity is a signed int64 count of nano-units
// (kQuantityScale = 1e9 sub-units per share/coin, i.e. 9 fractional decimal
// digits — the authoritative Alpaca maximum for fractional equity + crypto qty).
//
// Numerical safety: units are held within the int64 range with INT64_MIN
// EXCLUDED so negation and abs can never overflow (mirrors Python). Construction
// and +/- are checked via a __int128 intermediate and throw QuantityError on
// overflow — never wrap, saturate or truncate. notional = quantity * price_ticks
// is computed in __int128 (so the product cannot overflow) then round-half-up
// descaled and range-checked back into int64. This is the fixed-point value used
// across the Python<->native boundary; it carries no scale ambiguity because the
// scale is a compile-time constant shared with the Python type.
#pragma once

#include <cstdint>
#include <stdexcept>
#include <string>

namespace trading {

inline constexpr std::int64_t kQuantityScale = 1'000'000'000LL;  // 1e9 nano-units, 9 dp
inline constexpr std::int32_t kQuantityDecimals = 9;
inline constexpr std::int64_t kQuantityMaxUnits = 9'223'372'036'854'775'807LL;   // INT64_MAX
inline constexpr std::int64_t kQuantityMinUnits = -9'223'372'036'854'775'807LL;  // INT64_MIN+1

class QuantityError : public std::runtime_error {
public:
    using std::runtime_error::runtime_error;
};

class Quantity {
public:
    Quantity() : units_(0) {}
    explicit Quantity(std::int64_t units) : units_(check_units(units)) {}

    static Quantity from_units(std::int64_t units) { return Quantity(units); }
    static Quantity from_shares(std::int64_t shares) {
        return Quantity(narrow(static_cast<__int128>(shares) * kQuantityScale));
    }
    static Quantity zero() { return Quantity(0); }

    std::int64_t units() const { return units_; }
    bool is_zero() const { return units_ == 0; }
    bool is_integral() const { return units_ % kQuantityScale == 0; }
    int sign() const { return (units_ > 0) - (units_ < 0); }

    Quantity operator+(const Quantity& o) const {
        return Quantity(narrow(static_cast<__int128>(units_) + o.units_));
    }
    Quantity operator-(const Quantity& o) const {
        return Quantity(narrow(static_cast<__int128>(units_) - o.units_));
    }
    Quantity operator-() const { return Quantity(-units_); }  // INT64_MIN excluded -> safe
    Quantity abs() const { return Quantity(units_ < 0 ? -units_ : units_); }

    bool operator==(const Quantity& o) const { return units_ == o.units_; }
    bool operator!=(const Quantity& o) const { return units_ != o.units_; }
    bool operator<(const Quantity& o) const { return units_ < o.units_; }
    bool operator<=(const Quantity& o) const { return units_ <= o.units_; }
    bool operator>(const Quantity& o) const { return units_ > o.units_; }
    bool operator>=(const Quantity& o) const { return units_ >= o.units_; }

    // Monetary notional in price-ticks = shares * price_ticks, computed in __int128
    // (cannot overflow), round-half-up descaled, range-checked back into int64.
    std::int64_t notional_ticks(std::int64_t price_ticks) const {
        const __int128 prod = static_cast<__int128>(units_) * price_ticks;
        const __int128 scale = kQuantityScale;
        __int128 q = prod / scale;
        const __int128 r = prod % scale;
        const __int128 twice = (r < 0 ? -r : r) * 2;
        if (twice >= scale) q += (prod < 0 ? -1 : 1);  // round half away from zero
        if (q > kQuantityMaxUnits ||
            q < static_cast<__int128>(-9'223'372'036'854'775'807LL - 1)) {
            throw QuantityError("notional overflow");
        }
        return static_cast<std::int64_t>(q);
    }

    std::string to_string() const {
        const bool neg = units_ < 0;
        std::uint64_t mag = neg ? static_cast<std::uint64_t>(-(units_ + 1)) + 1ULL
                                : static_cast<std::uint64_t>(units_);
        std::uint64_t whole = mag / static_cast<std::uint64_t>(kQuantityScale);
        std::uint64_t frac = mag % static_cast<std::uint64_t>(kQuantityScale);
        std::string out = (neg ? "-" : "") + std::to_string(whole);
        if (frac != 0) {
            std::string fs = std::to_string(frac);
            fs.insert(fs.begin(), static_cast<std::size_t>(kQuantityDecimals) - fs.size(), '0');
            while (!fs.empty() && fs.back() == '0') fs.pop_back();
            out += "." + fs;
        }
        return out;
    }

private:
    static std::int64_t check_units(std::int64_t u) {
        if (u < kQuantityMinUnits || u > kQuantityMaxUnits) {
            throw QuantityError("quantity units outside representable int64 range");
        }
        return u;
    }
    static std::int64_t narrow(__int128 v) {
        if (v < kQuantityMinUnits || v > kQuantityMaxUnits) {
            throw QuantityError("quantity arithmetic overflow");
        }
        return static_cast<std::int64_t>(v);
    }

    std::int64_t units_;
};

}  // namespace trading
