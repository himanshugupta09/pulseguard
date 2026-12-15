import { Platform, StyleSheet } from "react-native";

export const colors = {
  background: "#0c111a",
  surface: "#131c29",
  raised: "#192536",
  input: "#0f1622",
  border: "#2b3a50",
  text: "#f3f6fc",
  muted: "#a6b6ca",
  dim: "#8397b0",
  brand: "#ffb86a",
  brandTint: "#32261f",
  brandInk: "#22160c",
  success: "#68e3b0",
  successTint: "#15322d",
  warning: "#ffcc82",
  warningTint: "#382b20",
  danger: "#ff9cab",
  dangerTint: "#382330",
};

export const pageWidth = 1100;
export const mono = Platform.select({ android: "monospace", ios: "Menlo", default: "monospace" });

export const textStyles = StyleSheet.create({
  title: { color: colors.text, fontSize: 34, fontWeight: "800", letterSpacing: -1.1 },
  heading: { color: colors.text, fontSize: 20, fontWeight: "700", letterSpacing: -0.28 },
  body: { color: colors.text, fontSize: 15, lineHeight: 22 },
  muted: { color: colors.muted, fontSize: 14, lineHeight: 21 },
  small: { color: colors.muted, fontSize: 12, lineHeight: 18 },
  label: { color: colors.text, fontSize: 13, lineHeight: 18, fontWeight: "700" },
  code: { color: colors.muted, fontSize: 13, lineHeight: 21, fontFamily: mono },
});
