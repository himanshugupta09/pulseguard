import Feather from "@expo/vector-icons/Feather";
import { useState } from "react";
import { KeyboardAvoidingView, Platform, ScrollView, StyleSheet, Text, useWindowDimensions, View } from "react-native";
import { Brand, Button, Field, Notice } from "@/components/ui";
import { colors, textStyles } from "@/components/theme";
import { api } from "@/lib/api";
import { messageFrom } from "@/lib/monitoring";
import { didSessionExpire, setToken } from "@/lib/storage";

export default function Login() {
  const wide = useWindowDimensions().width >= 880;
  const [register, setRegister] = useState(false);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [working, setWorking] = useState<"account" | "demo" | null>(null);
  const [error, setError] = useState<string>();

  async function signIn(demo = false) {
    if (working) return;
    setError(undefined);
    const credentials = { email: email.trim(), password };
    if (!demo && (!credentials.email || !password)) {
      setError("Enter your email address and password.");
      return;
    }
    if (!demo && register && Array.from(password).length < 15) {
      setError("Choose a password with at least 15 characters.");
      return;
    }
    setWorking(demo ? "demo" : "account");
    try {
      if (!demo && register) {
        await api.auth.register(credentials);
        setRegister(false);
      }
      const token = demo ? await api.auth.demo() : await api.auth.login(credentials);
      await setToken(token.access_token, token.expires_in);
    } catch (cause) {
      setError(messageFrom(cause));
    } finally {
      setWorking(null);
    }
  }

  return (
    <KeyboardAvoidingView style={styles.fill} behavior={Platform.OS === "ios" ? "padding" : undefined}>
      <ScrollView style={styles.fill} contentContainerStyle={styles.center} keyboardShouldPersistTaps="handled">
        <View style={[styles.layout, wide && styles.split]}>
          <View style={styles.intro}>
            <Brand />
            <Text style={[styles.introTitle, wide && styles.introTitleWide]}>API uptime and contract monitoring</Text>
            {wide && (
              <View accessible={false} pointerEvents="none" style={styles.pulseGraphic}>
                <View style={styles.pulseOuter}><View style={styles.pulseInner} /></View>
                <Feather name="activity" size={112} color={colors.brand} style={styles.pulseIcon} />
              </View>
            )}
          </View>
          <View style={styles.panel}>
            <Text accessibilityRole="header" style={textStyles.heading}>{register ? "Create your account" : "Sign in"}</Text>
            <Field label="Email address" placeholder="you@example.com" autoComplete="email" keyboardType="email-address"
              autoCapitalize="none" autoCorrect={false} value={email} onChangeText={setEmail} editable={!working} />
            <Field label="Password" placeholder={register ? "At least 15 characters" : "Your password"}
              autoComplete={register ? "new-password" : "current-password"} secureTextEntry value={password}
              onChangeText={setPassword} onSubmitEditing={() => void signIn()} editable={!working} />
            {error && <Notice message={error} error />}
            {!error && didSessionExpire() && <Notice message="Your session expired. Sign in to continue." />}
            <Button label={register ? "Create account" : "Sign in"} icon="arrow-right" wide
              onPress={() => void signIn()} pending={working === "account"} disabled={working === "demo"} />
            <View style={styles.accountSwitch}>
              <Button label={register ? "Back to sign in" : "Create an account"} variant="quiet" disabled={!!working}
                onPress={() => { setRegister(!register); setError(undefined); }} />
            </View>
            <View style={styles.demo}>
              <Button label="Try Live Demo" icon="zap" variant="primary" wide onPress={() => void signIn(true)}
                pending={working === "demo"} disabled={working === "account"} />
              <Text style={[textStyles.small, styles.demoCaption]}>Explore with two sample monitors. No sign-up needed.</Text>
            </View>
          </View>
        </View>
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

const styles = StyleSheet.create({
  fill: { flex: 1 },
  center: { flexGrow: 1, padding: 22, alignItems: "center", justifyContent: "center" },
  layout: { width: "100%", maxWidth: 440, gap: 24 },
  split: { flexDirection: "row", alignItems: "center", maxWidth: 960, gap: 48 },
  intro: { flex: 1, gap: 16 },
  introTitle: { color: colors.text, fontSize: 25, fontWeight: "800", letterSpacing: -0.6 },
  introTitleWide: { fontSize: 48, letterSpacing: -1.8, lineHeight: 53 },
  panel: { flex: 1, backgroundColor: colors.surface, borderRadius: 19, borderWidth: 1, borderColor: colors.border, padding: 20, gap: 14 },
  accountSwitch: { alignItems: "center" },
  demo: { gap: 8, paddingTop: 15, borderTopWidth: 1, borderTopColor: colors.border },
  demoCaption: { textAlign: "center" },
  pulseGraphic: { height: 142, maxWidth: 340, borderRadius: 14, alignItems: "center", justifyContent: "center", backgroundColor: colors.brandTint, overflow: "hidden" },
  pulseOuter: { width: 208, height: 208, borderRadius: 104, borderWidth: 1, borderColor: "#584030", alignItems: "center", justifyContent: "center" },
  pulseInner: { width: 148, height: 148, borderRadius: 74, borderWidth: 1, borderColor: "#745238" },
  pulseIcon: { position: "absolute" },
});
