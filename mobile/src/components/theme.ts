import { Platform, StyleSheet } from "react-native";

export const colors = {
  background: "#0B0F19",
  surface: "#111827",
  raised: "#192536",
  input: "#0f1622",
  border: "#1F2937",
  text: "#f3f6fc",
  muted: "#a6b6ca",
  dim: "#8397b0",
  brand: "#38BDF8",
  brandTint: "#102938",
  brandInk: "#071822",
  success: "#10B981",
  successTint: "#15322d",
  warning: "#F59E0B",
  warningTint: "#382b20",
  danger: "#EF4444",
  dangerTint: "#382330",
};

export const pageWidth = 1180;
export const mono = Platform.select({ android: "monospace", ios: "Menlo", default: "monospace" });

const wrap = Platform.OS === "web" ? { overflowWrap: "anywhere" as const } : {};

export const textStyles = StyleSheet.create({
  title: { color: colors.text, fontSize: 34, fontWeight: "800", letterSpacing: -1.1 },
  heading: { color: colors.text, fontSize: 20, fontWeight: "700", letterSpacing: -0.28 },
  body: { color: colors.text, fontSize: 15, lineHeight: 22 },
  muted: { ...wrap, color: colors.muted, fontSize: 14, lineHeight: 21 },
  small: { color: colors.muted, fontSize: 12, lineHeight: 18 },
  label: { color: colors.text, fontSize: 13, lineHeight: 18, fontWeight: "700" },
  code: { ...wrap, minWidth: 0, color: colors.muted, fontSize: 13, lineHeight: 21, fontFamily: mono },
});
