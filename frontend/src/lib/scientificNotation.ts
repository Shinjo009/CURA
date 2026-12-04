const SUPER: Record<string, string> = {
  "0": "⁰",
  "1": "¹",
  "2": "²",
  "3": "³",
  "4": "⁴",
  "5": "⁵",
  "6": "⁶",
  "7": "⁷",
  "8": "⁸",
  "9": "⁹",
  "+": "⁺",
  "-": "⁻",
};

function exp(value: string): string {
  return [...value].map((ch) => SUPER[ch] ?? ch).join("");
}

/** 10^3 and kg/m^2 become 10³ and kg/m². URLs and identifiers are left alone. */
export function formatScientificNotation(text: string): string {
  if (!text || !text.includes("^")) return text;
  return text
    .replace(/(?<![:/\w.])(\b10)\s*\^\s*(-?\d+)\b/g, (_, base, n) => base + exp(n))
    .replace(/(?<=\/)([A-Za-zµ]{1,3})\s*\^\s*(-?\d+)\b/g, (_, unit, n) => unit + exp(n));
}
