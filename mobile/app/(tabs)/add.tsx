import { router } from "expo-router";
import { useState } from "react";
import { StyleSheet, Switch, Text, View } from "react-native";
import { Button, card, Field, Notice, Page, PageHeader } from "@/components/ui";
import { colors, textStyles } from "@/components/theme";
import { api, type Contract } from "@/lib/api";
import { messageFrom, sampleMonitor } from "@/lib/monitoring";

const initialForm = { name: "", url: "", expectedStatus: "200", contract: "", strict: false };
const maxContractLength = 65536;

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isContract(value: unknown, depth = 0): value is Contract {
  if (depth > 64 || !record(value) || (value.nullable !== undefined && typeof value.nullable !== "boolean")) return false;
  const fields = Object.keys(value).filter((key) => key !== "type" && key !== "nullable");
  switch (value.type) {
    case "object": {
      const properties = value.properties;
      if (fields.some((key) => key !== "properties" && key !== "required")) return false;
      if (!record(properties) || !Object.values(properties).every((child) => isContract(child, depth + 1))) return false;
      if (value.required === undefined) return true;
      return Array.isArray(value.required) && new Set(value.required).size === value.required.length &&
        value.required.every((key: unknown) => typeof key === "string" && Object.hasOwn(properties, key));
    }
    case "array": return fields.every((key) => key === "items") && isContract(value.items, depth + 1);
    case "string": case "integer": case "number": case "boolean": return fields.length === 0;
    default: return false;
  }
}

function parseContract(text: string): Contract | null {
  if (text.length > maxContractLength) throw new Error("The expected contract is too large for the editor.");
  if (!text.trim()) return null;
  let value: unknown;
  try {
    value = JSON.parse(text);
  } catch {
    throw new Error("Enter valid JSON in the expected contract editor.");
  }
  if (value === null) return null;
  if (!isContract(value)) throw new Error("Use supported type descriptors and fields. Load the sample preset for an example.");
  return value;
}

export default function AddMonitor() {
  const [form, setForm] = useState(initialForm);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string>();
  const [contractError, setContractError] = useState<string>();

  function update<K extends keyof typeof form>(field: K, value: (typeof form)[K]) {
    setForm((previous) => ({ ...previous, [field]: value }));
  }

  async function submit() {
    if (pending) return;
    setError(undefined);
    setContractError(undefined);
    try {
      const name = form.name.trim();
      const url = form.url.trim();
      const expectedStatus = Number(form.expectedStatus.trim());
      if (!name) throw new Error("Enter a name for this monitor.");
      if (!/^https?:\/\/[^\s]+$/i.test(url)) throw new Error("Enter a complete HTTP or HTTPS target URL.");
      if (!/^\d{3}$/.test(form.expectedStatus.trim()) || expectedStatus < 200 || expectedStatus > 599) {
        throw new Error("Choose an expected HTTP status between 200 and 599.");
      }
      let contract: Contract | null;
      try {
        contract = parseContract(form.contract);
        if ([204, 205, 304].includes(expectedStatus) && contract) {
          throw new Error("Leave the expected contract blank for a status-only response.");
        }
      } catch (cause) {
        setContractError(messageFrom(cause));
        return;
      }
      setPending(true);
      const endpoint = await api.endpoints.create({
        name,
        url,
        expected_status: expectedStatus,
        body_contract: contract,
        strict_mode: form.strict,
      });
      setForm(initialForm);
      router.push({ pathname: "/endpoint/[id]", params: { id: endpoint.id } });
    } catch (cause) {
      setError(messageFrom(cause));
    } finally {
      setPending(false);
    }
  }

  return (
    <Page narrow>
      <PageHeader title="Add Monitor" description="Choose a public endpoint and define the response you expect." />
      <View style={card.panel}>
        <View style={card.between}>
          <Text accessibilityRole="header" style={textStyles.heading}>Monitor settings</Text>
          <Button label="Load Sample Preset" icon="zap" disabled={pending} onPress={() => {
            setForm({ ...sampleMonitor, strict: false });
            setError(undefined);
            setContractError(undefined);
          }} />
        </View>
        <Field label="Monitor name" value={form.name} placeholder="Production health check" maxLength={200}
          editable={!pending} onChangeText={(value) => update("name", value)} />
        <Field label="Target URL" value={form.url} placeholder="https://api.example.com/health" maxLength={2048}
          editable={!pending} autoCapitalize="none" autoCorrect={false} keyboardType="url"
          onChangeText={(value) => update("url", value)} />
        <View style={styles.twoColumns}>
          <View style={styles.column}><Field label="HTTP method" value="GET" editable={false} help="The API uses GET for probes." /></View>
          <View style={styles.column}><Field label="Expected status code" value={form.expectedStatus} placeholder="200"
            keyboardType="number-pad" editable={!pending} maxLength={3} onChangeText={(value) => {
              update("expectedStatus", value);
              setContractError(undefined);
            }} /></View>
        </View>
        <Field label="Expected contract (JSON)" value={form.contract} multiline code autoCapitalize="none"
          autoCorrect={false} editable={!pending} maxLength={maxContractLength} placeholder={'{\n  "type": "object",\n  "properties": {}\n}'}
          help="Use a type descriptor. Leave blank to check only the HTTP status."
          onChangeText={(value) => {
            update("contract", value);
            setContractError(undefined);
          }} />
        {contractError && <Notice message={contractError} error />}
        <View style={styles.switchRow}>
          <View style={styles.switchCopy}>
            <Text style={textStyles.label}>Strict mode</Text>
            <Text style={textStyles.small}>Flag undeclared fields in JSON responses.</Text>
          </View>
          <Switch accessibilityLabel="Strict mode" value={form.strict} disabled={pending}
            trackColor={{ false: colors.border, true: colors.brand }} thumbColor={colors.text}
            onValueChange={(value) => update("strict", value)} />
        </View>
        {error && <Notice message={error} error />}
        <Button label={pending ? "Saving monitor…" : "Create Monitor"} variant="primary" icon="plus"
          onPress={() => void submit()} pending={pending} />
      </View>
    </Page>
  );
}

const styles = StyleSheet.create({
  twoColumns: { flexDirection: "row", flexWrap: "wrap", gap: 13 },
  column: { flex: 1, flexBasis: 135, alignSelf: "flex-start" },
  switchRow: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: 12, paddingVertical: 8 },
  switchCopy: { flexShrink: 1, gap: 3 },
});
