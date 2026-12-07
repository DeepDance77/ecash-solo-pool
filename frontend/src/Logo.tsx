// DeepDance-Logo: dasselbe Icon wie im App Store und als Tab-Symbol (frontend/public/favicon.svg). Reine Grafik, keine Daten.
export function Logo({ size = 44 }: { size?: number }) {
  return <img className="logo" src="/favicon.svg" width={size} height={size} alt="" aria-hidden="true" decoding="async" />;
}

export const BRAND_NAME = "DeepDance eCash XEC Solo Node";
