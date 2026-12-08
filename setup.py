from setuptools import find_packages, setup

setup(
    name="bobber-dws-adapter",
    version="0.1.0",
    description="Generic DingTalk (dws) stream and minutes adapter CLI for Bobber",
    packages=find_packages(include=["bobber_dws*"]),
    python_requires=">=3.9",
    entry_points={
        "console_scripts": [
            "bobber-dws=bobber_dws.cli:main",
        ],
    },
)
