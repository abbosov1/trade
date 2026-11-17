"use client";

import React, {
  createContext,
  useContext,
  useState,
  useEffect,
  useCallback,
  useMemo,
} from "react";
import {
  TimezoneId,
  TimezoneOption,
  DEFAULT_TIMEZONE,
  TIMEZONE_STORAGE_KEY,
  SUPPORTED_TIMEZONES,
  getTimezoneOption,
  isSupportedTimezone,
} from "@/lib/timezone";

export interface TimezoneContextValue {
  timezone: TimezoneId;
  setTimezone: (tz: TimezoneId) => void;
  timezoneOption: TimezoneOption;
  isHydrated: boolean;
}

const defaultContextValue: TimezoneContextValue = {
  timezone: DEFAULT_TIMEZONE,
  setTimezone: () => {},
  timezoneOption: SUPPORTED_TIMEZONES[0],
  isHydrated: false,
};

const TimezoneContext = createContext<TimezoneContextValue>(defaultContextValue);

export function TimezoneProvider({ children }: { children: React.ReactNode }) {
  // Always initialize with DEFAULT_TIMEZONE ("Asia/Tashkent") to prevent SSR hydration mismatch
  const [timezone, setTimezoneState] = useState<TimezoneId>(DEFAULT_TIMEZONE);
  const [isHydrated, setIsHydrated] = useState<boolean>(false);

  // Sync with localStorage on client mount
  useEffect(() => {
    try {
      const stored = localStorage.getItem(TIMEZONE_STORAGE_KEY);
      if (stored && isSupportedTimezone(stored)) {
        setTimezoneState(stored);
      }
    } catch {
      // localStorage may be unavailable in private browsing or security sandbox
    } finally {
      setIsHydrated(true);
    }
  }, []);

  const setTimezone = useCallback((nextTz: TimezoneId) => {
    if (!isSupportedTimezone(nextTz)) return;
    setTimezoneState(nextTz);
    try {
      localStorage.setItem(TIMEZONE_STORAGE_KEY, nextTz);
    } catch {
      // localStorage write error ignored
    }
  }, []);

  const timezoneOption = useMemo(
    () => getTimezoneOption(timezone),
    [timezone]
  );

  const value = useMemo<TimezoneContextValue>(
    () => ({
      timezone,
      setTimezone,
      timezoneOption,
      isHydrated,
    }),
    [timezone, setTimezone, timezoneOption, isHydrated]
  );

  return (
    <TimezoneContext.Provider value={value}>
      {children}
    </TimezoneContext.Provider>
  );
}

export function useTimezone(): TimezoneContextValue {
  const context = useContext(TimezoneContext);
  return context || defaultContextValue;
}
