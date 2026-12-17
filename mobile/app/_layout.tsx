import { Stack } from "expo-router";
import { StatusBar } from "expo-status-bar";
import { StyleSheet, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import { Brand, Button, Loading } from "@/components/ui";
import { colors, pageWidth } from "@/components/theme";
import { useSessionToken } from "@/lib/session";
import { setToken } from "@/lib/storage";

export default function RootLayout() {
  const { token, revision } = useSessionToken();

  return (
    <SafeAreaView edges={["top", "left", "right"]} style={styles.app}>
      <StatusBar style="light" />
      {token === undefined ? (
        <View style={styles.boot}><Loading label="Opening PulseGuard…" /></View>
      ) : (
        <>
          {token && (
            <View style={styles.toolbar}>
              <View style={styles.toolbarInner}>
                <Brand />
                <View>
                  <Button label="Sign out" icon="log-out" variant="quiet" onPress={() => void setToken(null)} />
                </View>
              </View>
            </View>
          )}
          <Stack
            key={revision}
            screenOptions={{ headerShown: false, contentStyle: styles.app }}
          >
            <Stack.Protected guard={!!token} redirectTo="login">
              <Stack.Screen name="(tabs)" />
              <Stack.Screen name="endpoint/[id]" />
              <Stack.Screen name="incident/[id]" />
            </Stack.Protected>
            <Stack.Protected guard={!token} redirectTo="(tabs)">
              <Stack.Screen name="login" />
            </Stack.Protected>
            <Stack.Screen name="status/[slug]" />
          </Stack>
        </>
      )}
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  app: { flex: 1, backgroundColor: colors.background },
  boot: { flex: 1, justifyContent: "center", alignItems: "center" },
  toolbar: { backgroundColor: colors.surface, borderBottomWidth: 1, borderBottomColor: colors.border },
  toolbarInner: {
    width: "100%", maxWidth: pageWidth, alignSelf: "center", minHeight: 60, paddingHorizontal: 18,
    flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: 10,
  },
});
