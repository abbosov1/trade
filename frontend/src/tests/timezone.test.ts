import { describe, it, expect } from "vitest";
import {
  formatInTimezone,
  formatTimeInTimezone,
  formatDateInTimezone,
  getTimezoneAbbr,
  getMarketSessionSchedule,
  getChartTickFormatter,
  getChartTooltipFormatter,
  isSupportedTimezone,
  getTimezoneOption,
  SUPPORTED_TIMEZONES,
  DEFAULT_TIMEZONE,
  parseToDate,
} from "@/lib/timezone";

describe("Phase 9.5.2.4 Timezone Utility & Tashkent Local-Time Support", () => {
  describe("Configuration & Defaults", () => {
    it("defaults to Asia/Tashkent", () => {
      expect(DEFAULT_TIMEZONE).toBe("Asia/Tashkent");
    });

    it("supports exactly the four required IANA timezone options with specified labels", () => {
      expect(SUPPORTED_TIMEZONES).toHaveLength(4);
      const ids = SUPPORTED_TIMEZONES.map((o) => o.id);
      expect(ids).toEqual([
        "Asia/Tashkent",
        "UTC",
        "Europe/London",
        "America/New_York",
      ]);

      const tashkent = getTimezoneOption("Asia/Tashkent");
      expect(tashkent.label).toBe("Tashkent (UZT, UTC+05:00)");

      const utc = getTimezoneOption("UTC");
      expect(utc.label).toBe("UTC (UTC+00:00)");

      const london = getTimezoneOption("Europe/London");
      expect(london.label).toBe("London (GMT/BST)");

      const ny = getTimezoneOption("America/New_York");
      expect(ny.label).toBe("New York (EST/EDT)");
    });

    it("correctly identifies supported and unsupported timezones", () => {
      expect(isSupportedTimezone("Asia/Tashkent")).toBe(true);
      expect(isSupportedTimezone("UTC")).toBe(true);
      expect(isSupportedTimezone("Europe/London")).toBe(true);
      expect(isSupportedTimezone("America/New_York")).toBe(true);
      expect(isSupportedTimezone("Asia/Tokyo")).toBe(false);
      expect(isSupportedTimezone(null)).toBe(false);
      expect(isSupportedTimezone(undefined)).toBe(false);
    });
  });

  describe("Tashkent Local Time Conversion (UTC+05:00 fixed, non-DST)", () => {
    it("converts canonical UTC timestamp to Tashkent time (+5 hours)", () => {
      const utcIso = "2026-11-17T13:19:22.000Z";
      const result = formatInTimezone(utcIso, "Asia/Tashkent");
      expect(result).toBe("2026-11-17 18:19:22 UZT");
    });

    it("handles midnight date rollover when UTC + 5 crosses into the next calendar day", () => {
      const lateUtc = "2026-11-17T21:45:00.000Z";
      const result = formatInTimezone(lateUtc, "Asia/Tashkent");
      expect(result).toBe("2026-11-18 02:45:00 UZT");
    });

    it("formats time only without date when requested", () => {
      const utcIso = "2026-11-17T13:19:22.000Z";
      const result = formatTimeInTimezone(utcIso, "Asia/Tashkent", true, true);
      expect(result).toBe("18:19:22 UZT");

      const timeNoSeconds = formatTimeInTimezone(utcIso, "Asia/Tashkent", false, false);
      expect(timeNoSeconds).toBe("18:19");
    });

    it("formats date only in Tashkent timezone", () => {
      const lateUtc = "2026-11-17T21:45:00.000Z";
      const dateStr = formatDateInTimezone(lateUtc, "Asia/Tashkent");
      expect(dateStr).toBe("2026-11-18");
    });
  });

  describe("Daylight Saving Time (DST) Transitions", () => {
    it("handles London winter (GMT, UTC+00:00) vs London summer (BST, UTC+01:00)", () => {
      const winterUtc = new Date("2026-01-15T12:00:00Z");
      const summerUtc = new Date("2026-07-15T12:00:00Z");

      expect(getTimezoneAbbr(winterUtc, "Europe/London")).toBe("GMT");
      expect(getTimezoneAbbr(summerUtc, "Europe/London")).toBe("BST");

      const winterFormatted = formatInTimezone(winterUtc, "Europe/London");
      expect(winterFormatted).toBe("2026-01-15 12:00:00 GMT");

      const summerFormatted = formatInTimezone(summerUtc, "Europe/London");
      expect(summerFormatted).toBe("2026-07-15 13:00:00 BST");
    });

    it("handles New York winter (EST, UTC-05:00) vs New York summer (EDT, UTC-04:00)", () => {
      const winterUtc = new Date("2026-01-15T17:00:00Z");
      const summerUtc = new Date("2026-07-15T17:00:00Z");

      expect(getTimezoneAbbr(winterUtc, "America/New_York")).toBe("EST");
      expect(getTimezoneAbbr(summerUtc, "America/New_York")).toBe("EDT");

      const winterFormatted = formatInTimezone(winterUtc, "America/New_York");
      expect(winterFormatted).toBe("2026-01-15 12:00:00 EST");

      const summerFormatted = formatInTimezone(summerUtc, "America/New_York");
      expect(summerFormatted).toBe("2026-07-15 13:00:00 EDT");
    });
  });

  describe("Market Session Schedule Display", () => {
    it("produces exact requested Tashkent local market session times", () => {
      const refDate = new Date("2026-11-17T00:00:00Z");
      const sessions = getMarketSessionSchedule(refDate, "Asia/Tashkent");

      expect(sessions).toHaveLength(3);

      const london = sessions.find((s) => s.id === "london_open")!;
      expect(london.name).toBe("London Open");
      expect(london.localTime).toBe("13:00");
      expect(london.utcTime).toBe("08:00 UTC");
      expect(london.timezoneAbbr).toBe("UZT");

      const overlap = sessions.find((s) => s.id === "london_ny_overlap")!;
      expect(overlap.name).toBe("London / NY Overlap");
      expect(overlap.localTime).toBe("18:30");
      expect(overlap.utcTime).toBe("13:30 UTC");
      expect(overlap.timezoneAbbr).toBe("UZT");

      const nyse = sessions.find((s) => s.id === "nyse_open")!;
      expect(nyse.name).toBe("NYSE Open");
      expect(nyse.localTime).toBe("19:30");
      expect(nyse.utcTime).toBe("14:30 UTC");
      expect(nyse.timezoneAbbr).toBe("UZT");
    });

    it("correctly produces UTC market session times when UTC is selected", () => {
      const refDate = new Date("2026-11-17T00:00:00Z");
      const sessions = getMarketSessionSchedule(refDate, "UTC");

      const london = sessions.find((s) => s.id === "london_open")!;
      expect(london.localTime).toBe("08:00");

      const overlap = sessions.find((s) => s.id === "london_ny_overlap")!;
      expect(overlap.localTime).toBe("13:30");

      const nyse = sessions.find((s) => s.id === "nyse_open")!;
      expect(nyse.localTime).toBe("14:30");
    });
  });

  describe("Lightweight Charts Integration", () => {
    it("provides tickMarkFormatter with time in selected timezone", () => {
      const formatter = getChartTickFormatter("Asia/Tashkent");
      // Unix epoch for 2026-11-17 13:30:00 UTC = 1794922200
      const epochSeconds = 1794922200;
      // tickMarkType 3 is Time
      const tick = formatter(epochSeconds, 3, "en-US");
      expect(tick).toBe("18:30");
    });

    it("provides tooltip timeFormatter with full localized date and time", () => {
      const formatter = getChartTooltipFormatter("Asia/Tashkent");
      const epochSeconds = 1794922200;
      const tooltip = formatter(epochSeconds);
      expect(tooltip).toBe("2026-11-17 18:30 UZT");
    });
  });

  describe("Safety & Edge Cases", () => {
    it("handles null, undefined, empty, or invalid dates gracefully", () => {
      expect(formatInTimezone(null, "Asia/Tashkent")).toBe("--");
      expect(formatInTimezone(undefined, "Asia/Tashkent")).toBe("--");
      expect(formatInTimezone("invalid-date-string", "Asia/Tashkent")).toBe("--");
      expect(formatTimeInTimezone(null, "Asia/Tashkent")).toBe("--");
      expect(formatDateInTimezone(null, "Asia/Tashkent")).toBe("--");
      expect(parseToDate("   ")).toBeNull();
    });

    it("handles numeric timestamps in seconds vs milliseconds", () => {
      // Seconds (under 1e11)
      const sec = 1794922200;
      expect(formatTimeInTimezone(sec, "UTC", false, false)).toBe("13:30");

      // Milliseconds
      const ms = 1794922200000;
      expect(formatTimeInTimezone(ms, "UTC", false, false)).toBe("13:30");
    });
  });
});
