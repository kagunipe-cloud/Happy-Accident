#region Using declarations
using System;
using System.ComponentModel;
using System.ComponentModel.DataAnnotations;
using NinjaTrader.Cbi;
using NinjaTrader.NinjaScript;
using NinjaTrader.NinjaScript.Strategies;
#endregion

// Happy Accident — same play as through_hvn; opposite side; swap(red stop, red target) brackets.
// Python: run_through_hvn --revisit through_hvn_inv (red engine + mirror_leg export).
// FSM: acceptance_zones_locator/through_hvn.py; neighbors = through_hvn pick; through-fill at retest.

namespace NinjaTrader.NinjaScript.Strategies
{
    public class ThroughHvnInv : Strategy
    {
        private enum Phase { None, A, B, Retest }
        private enum BreakDir { None, Up, Down }

        private int zoneLoTicks;
        private int zoneHiTicks;
        private int hvnTicks;
        private BreakDir breakDir;
        private Phase phase;
        private bool inTraverse;
        private bool watchNeighbor;

        [NinjaScriptProperty]
        [Display(Name = "Zone lo (ticks)", Order = 1)]
        public int ZoneLo { get; set; }

        [NinjaScriptProperty]
        [Display(Name = "Zone hi (ticks)", Order = 2)]
        public int ZoneHi { get; set; }

        [NinjaScriptProperty]
        [Display(Name = "Formation HVN (ticks)", Order = 3)]
        public int FormationHvn { get; set; }

        [NinjaScriptProperty]
        [Display(Name = "Mirror side (Happy Accident)", Description = "Opposite of through_hvn at retest", Order = 4)]
        public bool InvertSide { get; set; } = true;

        [NinjaScriptProperty]
        [Display(Name = "Stop zone lo (ticks)", Description = "From through_hvn neighbor pick — same for inv", Order = 10)]
        public int StopZoneLo { get; set; }

        [NinjaScriptProperty]
        [Display(Name = "Stop zone hi (ticks)", Order = 11)]
        public int StopZoneHi { get; set; }

        [NinjaScriptProperty]
        [Display(Name = "Target zone lo (ticks)", Order = 12)]
        public int TargetZoneLo { get; set; }

        [NinjaScriptProperty]
        [Display(Name = "Target zone hi (ticks)", Order = 13)]
        public int TargetZoneHi { get; set; }

        protected override void OnStateChange()
        {
            if (State == State.SetDefaults)
            {
                Name = "ThroughHvnInv";
                Calculate = Calculate.OnEachTick;
                EntriesPerDirection = 1;
                EntryHandling = EntryHandling.AllEntries;
                IsExitOnSessionCloseStrategy = true;
                ExitOnSessionCloseSeconds = 30;
            }
        }

        protected override void OnBarUpdate()
        {
            if (CurrentBar < 2)
                return;

            double prev = Close[1];
            double cur = Close[0];
            int p0 = PriceToTick(prev);
            int p1 = PriceToTick(cur);

            if (zoneLoTicks == 0 && ZoneLo > 0 && ZoneHi > ZoneLo)
            {
                zoneLoTicks = ZoneLo;
                zoneHiTicks = ZoneHi;
                hvnTicks = FormationHvn > 0 ? FormationHvn : (ZoneLo + ZoneHi) / 2;
            }

            if (breakDir == BreakDir.None)
                return;

            AdvanceFsm(p0, p1);

            if (phase != Phase.Retest)
                return;

            bool retestDown = breakDir == BreakDir.Down && p0 < zoneLoTicks && p1 >= zoneLoTicks && p1 >= hvnTicks;
            bool retestUp = breakDir == BreakDir.Up && p0 > zoneHiTicks && p1 <= zoneHiTicks && p1 <= hvnTicks;
            if (!retestDown && !retestUp)
                return;

            if (StopZoneHi <= StopZoneLo || TargetZoneHi <= TargetZoneLo)
            {
                Print("ThroughHvnInv: set stop/target neighbor zones (through_hvn pick) before entry");
                return;
            }

            bool breakWasDown = breakDir == BreakDir.Down;
            bool tradeLong = ThroughHvnBrackets.TradeLong(breakWasDown, InvertSide);
            bool baseLong = ThroughHvnBrackets.ThroughHvnBaseLong(breakWasDown);
            int stopTick;
            int targetTick;
            if (InvertSide)
            {
                ThroughHvnBrackets.MirroredEdgeTicks(
                    baseLong,
                    StopZoneLo,
                    StopZoneHi,
                    TargetZoneLo,
                    TargetZoneHi,
                    out stopTick,
                    out targetTick);
            }
            else
            {
                ThroughHvnBrackets.EdgeTicks(
                    tradeLong,
                    StopZoneLo,
                    StopZoneHi,
                    TargetZoneLo,
                    TargetZoneHi,
                    out stopTick,
                    out targetTick);
            }

            double stopPx = stopTick * 0.01;
            double targetPx = targetTick * 0.01;

            // Through-fill: enter on this print (retest bar), not a resting HVN limit.
            string tag = "HvnInv";
            if (tradeLong)
            {
                EnterLong(tag);
                SetStopLoss(tag, CalculationMode.Price, stopPx, false);
                SetProfitTarget(tag, CalculationMode.Price, targetPx);
            }
            else
            {
                EnterShort(tag);
                SetStopLoss(tag, CalculationMode.Price, stopPx, false);
                SetProfitTarget(tag, CalculationMode.Price, targetPx);
            }

            ResetFsm();
        }

        private void AdvanceFsm(int p0, int p1)
        {
            if (phase == Phase.A)
            {
                if (breakDir == BreakDir.Down)
                {
                    if (!inTraverse && p0 < zoneLoTicks && p1 >= zoneLoTicks)
                        inTraverse = true;
                    else if (inTraverse && p1 > zoneHiTicks)
                    {
                        phase = Phase.B;
                        inTraverse = false;
                        watchNeighbor = true;
                    }
                }
                else
                {
                    if (!inTraverse && p0 > zoneHiTicks && p1 <= zoneHiTicks)
                        inTraverse = true;
                    else if (inTraverse && p1 < zoneLoTicks)
                    {
                        phase = Phase.B;
                        inTraverse = false;
                        watchNeighbor = true;
                    }
                }
            }
            else if (phase == Phase.B)
            {
                if (breakDir == BreakDir.Down)
                {
                    if (!inTraverse && p0 > zoneHiTicks && p1 <= zoneHiTicks)
                        inTraverse = true;
                    else if (inTraverse && p1 < zoneLoTicks)
                    {
                        phase = Phase.Retest;
                        inTraverse = false;
                        watchNeighbor = false;
                    }
                }
                else
                {
                    if (!inTraverse && p0 < zoneLoTicks && p1 >= zoneLoTicks)
                        inTraverse = true;
                    else if (inTraverse && p1 > zoneHiTicks)
                    {
                        phase = Phase.Retest;
                        inTraverse = false;
                        watchNeighbor = false;
                    }
                }
            }
        }

        public void SignalDownBreak()
        {
            breakDir = BreakDir.Down;
            phase = Phase.A;
            inTraverse = false;
            watchNeighbor = false;
        }

        public void SignalUpBreak()
        {
            breakDir = BreakDir.Up;
            phase = Phase.A;
            inTraverse = false;
            watchNeighbor = false;
        }

        private void ResetFsm()
        {
            breakDir = BreakDir.None;
            phase = Phase.None;
            inTraverse = false;
            watchNeighbor = false;
        }

        private static int PriceToTick(double price) => (int)Math.Round(price * 100.0);
    }
}