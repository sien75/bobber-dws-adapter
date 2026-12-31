from setuptools import find_packages, setup

setup(
    name="dws-adapter",
    version="0.1.0",
    description="Standalone DingTalk CLI for reliable IM streams, incremental meeting minutes and webhook notifications via dws",
    packages=find_packages(include=["dws_adapter*"]),
    python_requires=">=3.9",
    entry_points={
        "console_scripts": [
            "dws-adapter=dws_adapter.cli:main",
        ],
    },
)
