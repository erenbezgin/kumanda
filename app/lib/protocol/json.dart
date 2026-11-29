/// Small typed accessors for decoded JSON.
///
/// Required fields throw [FormatException] when missing or of the wrong type;
/// optional fields of the wrong type read as null, so a newer bridge that adds
/// or changes an optional field does not break the app.
library;

typedef Json = Map<String, Object?>;

Json asJson(Object? value, String what) {
  if (value is Json) return value;
  throw FormatException('$what: expected a JSON object');
}

String reqString(Json json, String key) {
  final value = json[key];
  if (value is String) return value;
  throw FormatException('"$key": expected a string');
}

int reqInt(Json json, String key) {
  final value = json[key];
  if (value is int) return value;
  throw FormatException('"$key": expected an integer');
}

String? optString(Json json, String key) {
  final value = json[key];
  return value is String ? value : null;
}

int? optInt(Json json, String key) {
  final value = json[key];
  return value is int ? value : null;
}

num? optNum(Json json, String key) {
  final value = json[key];
  return value is num ? value : null;
}

bool? optBool(Json json, String key) {
  final value = json[key];
  return value is bool ? value : null;
}

Json? optJson(Json json, String key) {
  final value = json[key];
  return value is Json ? value : null;
}

List<Object?> optList(Json json, String key) {
  final value = json[key];
  return value is List ? value : const [];
}

/// ISO 8601 timestamps such as `2026-11-29T15:17:53.112Z`, always as UTC.
DateTime? optTime(Json json, String key) {
  final value = json[key];
  return value is String ? DateTime.tryParse(value)?.toUtc() : null;
}
