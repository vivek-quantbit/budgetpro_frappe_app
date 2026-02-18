from setuptools import setup, find_packages

with open("requirements.txt") as f:
    install_requires = f.read().strip().split("\n")

setup(
    name="budgetpro",
    version="1.0.0",
    description="BudgetPro — Advanced Budget Controlling for ERPNext v15 on Frappe Cloud",
    author="Your Organization",
    author_email="finance@yourorg.com",
    packages=find_packages(),
    zip_safe=False,
    include_package_data=True,
    install_requires=install_requires,
)
