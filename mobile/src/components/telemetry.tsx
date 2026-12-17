import { View } from "react-native";
import Svg, { Polyline } from "react-native-svg";
import { colors } from "./theme";

export function UptimeStrip({ results }: { results: boolean[] }) {
  return (
    <View
      accessible
      accessibilityLabel={results.filter(Boolean).length + " passed of " + results.length + " recent checks"}
      style={{ flexDirection: "row", gap: 3 }}
    >
      {Array.from({ length: 24 }, (_, i) => {
        const pass = results[i - 24 + results.length];
        return (
          <View
            key={i}
            style={{
              flex: 1,
              height: 20,
              borderRadius: 3,
              backgroundColor: pass === undefined ? colors.border : pass ? colors.success : colors.danger,
            }}
          />
        );
      })}
    </View>
  );
}

export function LatencyChart({ samples }: { samples: number[] }) {
  const peak = Math.max(1, ...samples);
  const points = samples.map(
    (v, i) => 2 + (i * 296) / Math.max(1, samples.length - 1) + "," + (54 - (v * 50) / peak),
  );
  return (
    <Svg height={60} width="100%" viewBox="0 0 300 60" preserveAspectRatio="none">
      <Polyline points={points.join(" ")} fill="none" stroke={colors.brand} strokeWidth={2} />
    </Svg>
  );
}
