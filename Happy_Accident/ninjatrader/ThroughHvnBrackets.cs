// Bracket ticks for stop_target=edges (matches acceptance_zones_locator/backtest_revisit legs_from_stop_target).

namespace NinjaTrader.NinjaScript.Strategies
{
    public static class ThroughHvnBrackets
    {
        /// <summary>
        /// One tick past stop zone far edge / target zone near edge (integer CL ticks).
        /// tradeLong = actual order side; neighbor zones are those through_hvn already picked.
        /// </summary>
        public static void EdgeTicks(
            bool tradeLong,
            int stopLo,
            int stopHi,
            int tgtLo,
            int tgtHi,
            out int stopTick,
            out int targetTick)
        {
            if (tradeLong)
            {
                stopTick = stopLo - 1;
                targetTick = tgtLo + 1;
            }
            else
            {
                stopTick = stopHi + 1;
                targetTick = tgtHi - 1;
            }
        }

        /// <summary>through_hvn trade side before Happy Accident flip (down break → short).</summary>
        public static bool ThroughHvnBaseLong(bool breakWasDown)
        {
            return !breakWasDown;
        }

        /// <summary>Happy Accident side: invert through_hvn when mirror mode.</summary>
        public static bool TradeLong(bool breakWasDown, bool invertSide = true)
        {
            bool baseLong = ThroughHvnBaseLong(breakWasDown);
            return invertSide ? !baseLong : baseLong;
        }

        /// <summary>
        /// Happy Accident: inv stop = base target tick, inv target = base stop tick (same neighbor bands).
        /// </summary>
        public static void MirroredEdgeTicks(
            bool baseLong,
            int stopLo,
            int stopHi,
            int tgtLo,
            int tgtHi,
            out int stopTick,
            out int targetTick)
        {
            EdgeTicks(baseLong, stopLo, stopHi, tgtLo, tgtHi, out int baseStop, out int baseTgt);
            stopTick = baseTgt;
            targetTick = baseStop;
        }
    }
}