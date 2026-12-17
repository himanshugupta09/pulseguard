import Feather from "@expo/vector-icons/Feather";
import { type ComponentProps, type ReactNode, useState } from "react";
import {
  ActivityIndicator,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  type TextInputProps,
  useWindowDimensions,
  View,
} from "react-native";
import type { Tone } from "@/lib/monitoring";
import { colors, mono, pageWidth, textStyles } from "./theme";

export type IconName = ComponentProps<typeof Feather>["name"];

export function Brand() {
  return (
    <View style={styles.brand}>
      <View style={styles.brandIcon}><Feather name="activity" size={22} color={colors.brand} /></View>
      <Text style={styles.wordmark}>PulseGuard</Text>
    </View>
  );
}

export function Button({
  label, onPress, variant = "secondary", icon, pending, disabled, wide,
}: {
  label: string;
  onPress: () => void;
  variant?: "primary" | "secondary" | "quiet" | "danger";
  icon?: IconName;
  pending?: boolean;
  disabled?: boolean;
  wide?: boolean;
}) {
  const [focused, setFocused] = useState(false);
  const ink = variant === "primary" ? colors.brandInk : variant === "danger" ? colors.danger : colors.text;
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityState={{ busy: !!pending, disabled: !!disabled || !!pending }}
      disabled={disabled || pending}
      onPress={onPress}
      onFocus={() => setFocused(true)}
      onBlur={() => setFocused(false)}
      style={({ pressed }) => [
        styles.button,
        variant === "primary" && styles.primary,
        variant === "quiet" && styles.quiet,
        variant === "danger" && styles.danger,
        wide && styles.wide,
        focused && styles.focused,
        (pressed || disabled) && styles.dimmed,
      ]}
    >
      {pending ? <ActivityIndicator size="small" color={ink} /> : icon && <Feather name={icon} size={16} color={ink} />}
      <Text style={[styles.buttonText, { color: ink }]}>{label}</Text>
    </Pressable>
  );
}

export function Page({ children, narrow = false }: { children: ReactNode; narrow?: boolean }) {
  const { width } = useWindowDimensions();
  return (
    <ScrollView
      style={styles.pageScroll}
      contentContainerStyle={styles.pageScrollContent}
      keyboardShouldPersistTaps="handled"
      showsVerticalScrollIndicator={false}
    >
      <View style={[styles.page, { paddingHorizontal: width >= 760 ? 32 : 18 }, narrow && styles.narrow]}>
        {children}
      </View>
    </ScrollView>
  );
}

export function PageHeader({ title, description, action }: { title: string; description?: string; action?: ReactNode }) {
  return (
    <View style={styles.pageHeader}>
      <View style={styles.pageTitle}>
        <Text accessibilityRole="header" style={textStyles.title}>{title}</Text>
        {description && <Text style={textStyles.muted}>{description}</Text>}
      </View>
      {action}
    </View>
  );
}

export function Field({ label, help, code, style, ...props }: TextInputProps & {
  label: string;
  help?: string;
  code?: boolean;
}) {
  const [focused, setFocused] = useState(false);
  return (
    <View style={styles.field}>
      <Text style={textStyles.label}>{label}</Text>
      <TextInput
        {...props}
        accessibilityLabel={label}
        placeholderTextColor={colors.dim}
        selectionColor={colors.brand}
        onFocus={(event) => { setFocused(true); props.onFocus?.(event); }}
        onBlur={(event) => { setFocused(false); props.onBlur?.(event); }}
        style={[styles.input, code && styles.codeInput, focused && styles.focused, style]}
      />
      {help && <Text style={textStyles.small}>{help}</Text>}
    </View>
  );
}

const toneColors = {
  neutral: { ink: colors.muted, fill: colors.raised },
  success: { ink: colors.success, fill: colors.successTint },
  warning: { ink: colors.warning, fill: colors.warningTint },
  danger: { ink: colors.danger, fill: colors.dangerTint },
};

export function Badge({ label, tone = "neutral" }: { label: string; tone?: Tone }) {
  const { ink, fill } = toneColors[tone];
  return (
    <View style={[styles.badge, { backgroundColor: fill }]}>
      <View style={[styles.statusDot, { backgroundColor: ink, shadowColor: ink, shadowOffset: {width:0,height:0}, shadowOpacity: 0.65, shadowRadius: 3 }]} />
      <Text style={[styles.badgeText, { color: ink }]}>{label}</Text>
    </View>
  );
}

export function Notice({ message, error, retry }: { message: string; error?: boolean; retry?: () => void }) {
  return (
    <View accessibilityRole={error ? "alert" : undefined} style={[styles.notice, error && styles.errorNotice]}>
      <Feather name={error ? "alert-circle" : "info"} size={17} color={error ? colors.danger : colors.muted} />
      <Text style={[textStyles.muted, styles.noticeText, error && { color: colors.danger }]}>{message}</Text>
      {retry && <Button label="Retry" onPress={retry} />}
    </View>
  );
}

export function Loading({ label }: { label: string }) {
  return (
    <View accessibilityLiveRegion="polite" style={styles.loading}>
      <ActivityIndicator color={colors.brand} />
      <Text style={textStyles.muted}>{label}</Text>
    </View>
  );
}

export function EmptyState({ icon, title, description, action }: {
  icon: IconName;
  title: string;
  description: string;
  action?: ReactNode;
}) {
  return (
    <View style={styles.empty}>
      <View style={styles.brandIcon}><Feather name={icon} size={20} color={colors.brand} /></View>
      <Text style={textStyles.heading}>{title}</Text>
      <Text style={[textStyles.muted, styles.emptyDescription]}>{description}</Text>
      {action}
    </View>
  );
}

export const card = StyleSheet.create({
  panel: {
    backgroundColor: colors.surface,
    borderColor: colors.border,
    borderWidth: 1,
    borderRadius: 16,
    padding: 20,
    gap: 16,
  },
  row: { flexDirection: "row", alignItems: "center", flexWrap: "wrap", gap: 10 },
  between: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: 10 },
});

const styles = StyleSheet.create({
  brand: { flexDirection: "row", alignItems: "center", gap: 10 },
  brandIcon: { width: 38, height: 38, alignItems: "center", justifyContent: "center", borderRadius: 11, backgroundColor: colors.brandTint },
  wordmark: { color: colors.text, fontSize: 20, fontWeight: "800", letterSpacing: -0.5 },
  button: {
    minHeight: 43,
    paddingHorizontal: 14,
    paddingVertical: 9,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 9,
    backgroundColor: colors.raised,
    alignItems: "center",
    justifyContent: "center",
    flexDirection: "row",
    gap: 8,
    alignSelf: "flex-start",
  },
  buttonText: { fontWeight: "700", fontSize: 13, lineHeight: 18, textAlign: "center" },
  primary: { backgroundColor: colors.brand, borderColor: colors.brand },
  quiet: { backgroundColor: "transparent", borderColor: "transparent" },
  danger: { backgroundColor: colors.dangerTint, borderColor: colors.dangerTint },
  wide: { alignSelf: "stretch" },
  focused: { borderColor: colors.brand },
  dimmed: { opacity: 0.6 },
  pageScroll: { flex: 1, backgroundColor: colors.background },
  pageScrollContent: { alignItems: "center", flexGrow: 1 },
  page: { width: "100%", maxWidth: pageWidth, paddingTop: 30, paddingBottom: 44, gap: 22 },
  narrow: { maxWidth: 800 },
  pageHeader: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", columnGap: 18, rowGap: 14 },
  pageTitle: { flexGrow: 1, flexShrink: 1, gap: 6 },
  field: { gap: 7 },
  input: {
    minHeight: 46,
    borderRadius: 9,
    borderWidth: 1,
    borderColor: colors.border,
    backgroundColor: colors.input,
    paddingHorizontal: 12,
    paddingVertical: 10,
    color: colors.text,
    fontSize: 15,
  },
  codeInput: { minHeight: 172, fontFamily: mono, fontSize: 13, lineHeight: 20, textAlignVertical: "top" },
  badge: { flexDirection: "row", alignItems: "center", alignSelf: "flex-start", paddingHorizontal: 8, paddingVertical: 5, gap: 6, borderRadius: 6 },
  badgeText: { fontSize: 11, lineHeight: 15, fontWeight: "800" },
  statusDot: { width: 6, height: 6, borderRadius: 3 },
  notice: { alignItems: "center", gap: 10, flexDirection: "row", flexWrap: "wrap", padding: 12, borderRadius: 9, backgroundColor: colors.raised },
  errorNotice: { backgroundColor: colors.dangerTint },
  noticeText: { flexGrow: 1, flexShrink: 1 },
  loading: { paddingVertical: 22, justifyContent: "center", alignItems: "center", flexDirection: "row", gap: 10 },
  empty: { padding: 28, alignItems: "center", gap: 11, borderRadius: 16, borderColor: colors.border, borderWidth: 1, backgroundColor: colors.surface },
  emptyDescription: { textAlign: "center" },
});
