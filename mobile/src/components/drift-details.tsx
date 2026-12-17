import { StyleSheet, Text, View } from "react-native";
import type { CheckRun } from "@/lib/api";
import { probeErrorLabel } from "@/lib/monitoring";
import { colors, textStyles } from "./theme";

const issueLabels: Record<string, string> = {
  missing_required: "Missing required key",
  type_mismatch: "Type mismatch",
  nullability_violation: "Unexpected null",
  unexpected_key: "Unexpected key",
  status_mismatch: "HTTP status mismatch",
  invalid_json: "Invalid JSON response",
};

export function DriftDetails({ run }: { run: CheckRun }) {
  return (
    <View style={styles.stack}>
      {run.error_code && <Text style={styles.error}>{probeErrorLabel(run.error_code)}</Text>}
      {run.differences.map((issue, index) => (
        <View key={`${issue.code}:${issue.path}:${index}`} style={styles.issue}>
          <Text style={textStyles.label}>{issueLabels[issue.code] ?? issue.code}</Text>
          <Text selectable style={textStyles.code}>{issue.path || "(response root)"}</Text>
          {(issue.expected != null || issue.actual != null) && (
            <View style={{flexDirection:"row",flexWrap:"wrap",gap:8}}>
              <Text style={[textStyles.code,{color:colors.danger,backgroundColor:colors.dangerTint}]}> Expected {issue.expected ?? "—"} </Text>
              <Text style={[textStyles.code,{color:colors.warning,backgroundColor:colors.warningTint}]}> Actual {issue.actual ?? "—"} </Text>
            </View>
          )}
        </View>
      ))}
      {run.diff_truncated && <Text style={textStyles.small}>Additional differences were omitted by the API.</Text>}
      {run.outcome === "passed" && <Text style={textStyles.small}>The response matched the contract.</Text>}
    </View>
  );
}

const styles = StyleSheet.create({
  stack: { gap: 7 },
  issue: { backgroundColor: colors.input, borderRadius: 8, borderLeftWidth: 2, borderLeftColor: colors.warning, padding: 10, gap: 3 },
  error: { color: colors.danger, fontSize: 13, fontWeight: "600" },
});
