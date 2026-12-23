"""SparkBuild's session settings on runtimes that refuse them (no Spark needed)."""

from pathlib import Path

from axis_pipeline.transforms.spark_runner import SPARK_CONF, SparkBuild, Target


class RefusingConf:
    """Mimics Databricks serverless: set() is refused for one key, and get() with a default
    value that is not one of the key's allowed values raises (Spark Connect validates it)."""

    def __init__(self, refused: str):
        self.values = {"spark.sql.timestampType": "TIMESTAMP_LTZ"}
        self.refused = refused

    def get(self, key, *default):
        if default and default[0] is not None and key == "spark.sql.timestampType":
            raise ValueError("INVALID_CONF_VALUE.OUT_OF_RANGE_OF_OPTIONS")
        return self.values.get(key, default[0] if default else None)

    def set(self, key, value):
        if key == self.refused:
            raise RuntimeError("CANNOT_MODIFY_CONFIG: not available on serverless")
        self.values[key] = value


class FakeSpark:
    def __init__(self, refused: str):
        self.conf = RefusingConf(refused)


def test_a_refused_setting_is_noted_and_the_build_goes_on(capsys):
    spark = FakeSpark(refused="spark.sql.timestampType")
    SparkBuild(spark, Target(root=Path("unused")))
    out = capsys.readouterr().out
    assert "note: could not set spark.sql.timestampType=TIMESTAMP_NTZ" in out
    assert "CANNOT_MODIFY_CONFIG" in out
    assert "using TIMESTAMP_LTZ" in out
    # the settings that were allowed are applied
    assert spark.conf.values["spark.sql.session.timeZone"] == SPARK_CONF["spark.sql.session.timeZone"]
    assert spark.conf.values["spark.sql.ansi.enabled"] == "true"
