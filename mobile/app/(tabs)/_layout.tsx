import Feather from "@expo/vector-icons/Feather";
import { Tabs } from "expo-router";
import { Platform, useWindowDimensions } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { colors, pageWidth } from "@/components/theme";

export default function TabLayout() {
  const { width } = useWindowDimensions();
  const { bottom } = useSafeAreaInsets();
  const wide = Platform.OS === "web" && width >= 760;

  return (
    <Tabs screenOptions={{
      headerShown: false,
      sceneStyle: { backgroundColor: colors.background },
      tabBarPosition: wide ? "top" : "bottom",
      tabBarLabelPosition: wide ? "beside-icon" : "below-icon",
      tabBarActiveTintColor: colors.brand,
      tabBarInactiveTintColor: colors.muted,
      tabBarActiveBackgroundColor: colors.brandTint,
      tabBarLabelStyle: { fontSize: 12, fontWeight: "700" },
      tabBarItemStyle: { borderRadius: 8 },
      tabBarStyle: {
        backgroundColor: colors.surface,
        borderColor: colors.border,
        paddingHorizontal: 10,
        ...(wide
          ? { alignSelf: "center", width: "100%", maxWidth: pageWidth, paddingVertical: 7, height: 52 }
          : { height: 62 + bottom, paddingTop: 4, paddingBottom: 7 + bottom }),
      },
    }}>
      <Tabs.Screen name="index" options={{
        title: "Monitors",
        tabBarIcon: ({ focused, size }) => <Feather name="activity" color={focused ? colors.brand : colors.muted} size={size} />,
      }} />
      <Tabs.Screen name="add" options={{
        title: "Add Monitor",
        tabBarIcon: ({ focused, size }) => <Feather name="plus-square" color={focused ? colors.brand : colors.muted} size={size} />,
      }} />
      <Tabs.Screen name="incidents" options={{
        title: "Incidents",
        tabBarIcon: ({ focused, size }) => <Feather name="alert-circle" color={focused ? colors.brand : colors.muted} size={size} />,
      }} />
      <Tabs.Screen name="alerts" options={{title:"Settings",tabBarIcon:({focused,size})=><Feather name="sliders" color={focused ? colors.brand : colors.muted} size={size}/>}} />
    </Tabs>
  );
}
