"""Curated mathematics concept taxonomy and problem-style metadata."""

from __future__ import annotations

MATH_CONCEPT_GROUPS: dict[str, tuple[str, ...]] = {
    "Arithmetic & Number Theory": (
        "Place value and operations",
        "Divisibility, GCD, and LCM",
        "Prime factorization",
        "Modular arithmetic",
        "Diophantine equations",
        "Number bases",
        "Rational and irrational numbers",
        "Sequences of integers",
    ),
    "Algebra": (
        "Linear equations",
        "Systems of equations",
        "Polynomials and factoring",
        "Exponents and radicals",
        "Inequalities",
        "Functions and transformations",
        "Quadratic equations",
        "Logarithms and exponentials",
        "Sequences and series",
        "Complex numbers",
    ),
    "Geometry": (
        "Angles and triangles",
        "Congruence and similarity",
        "Circles and tangent lines",
        "Coordinate geometry",
        "Area and volume",
        "Geometric transformations",
        "Solid geometry",
        "Geometric inequalities",
    ),
    "Trigonometry": (
        "Right-triangle ratios",
        "Unit circle",
        "Trigonometric identities",
        "Trigonometric equations",
        "Law of sines and cosines",
        "Graphs of trigonometric functions",
    ),
    "Calculus": (
        "Limits and continuity",
        "Derivatives",
        "Applications of derivatives",
        "Integrals",
        "Applications of integrals",
        "Infinite series",
        "Differential equations",
        "Multivariable calculus",
    ),
    "Probability & Statistics": (
        "Counting principles",
        "Probability rules",
        "Conditional probability",
        "Random variables",
        "Distributions",
        "Expected value and variance",
        "Descriptive statistics",
        "Hypothesis testing",
    ),
    "Combinatorics": (
        "Permutations and combinations",
        "Pigeonhole principle",
        "Inclusion-exclusion",
        "Recurrence relations",
        "Generating functions",
        "Graph theory",
        "Extremal combinatorics",
    ),
    "Linear Algebra": (
        "Vectors and matrices",
        "Matrix operations",
        "Determinants",
        "Systems of linear equations",
        "Vector spaces and subspaces",
        "Linear transformations",
        "Eigenvalues and eigenvectors",
    ),
    "Proof & Logic": (
        "Direct proof",
        "Proof by contradiction",
        "Mathematical induction",
        "Sets and logic",
        "Quantifiers",
        "Counterexamples",
    ),
}

# Branches of mathematics and the solving techniques the solver can offer.
# Branch names intentionally reuse the concept-taxonomy domains so the site
# presents one consistent set of mathematics areas.
MATH_BRANCHES: dict[str, tuple[str, ...]] = {
    "Arithmetic & Number Theory": (
        "Prime factorization",
        "Divisibility rules",
        "Modular arithmetic",
        "Euclidean algorithm",
        "Diophantine manipulation",
        "Proof by cases",
        "Chinese remainder theorem",
        "Fermat and Euler theorems",
        "Infinite descent",
        "Base conversion",
    ),
    "Algebra": (
        "Factoring",
        "Completing the square",
        "Substitution",
        "Elimination",
        "Inequality analysis",
        "Function transformation",
        "Quadratic formula",
        "Polynomial division",
        "Rational expressions",
        "Logarithm and exponential manipulation",
    ),
    "Geometry": (
        "Auxiliary construction",
        "Congruence and similarity",
        "Angle chasing",
        "Coordinate setup",
        "Area decomposition",
        "Circle theorems",
        "Power of a point",
        "Trigonometry in geometry",
        "Geometric transformations",
        "Triangle inequalities",
    ),
    "Trigonometry": (
        "Right-triangle ratios",
        "Identity manipulation",
        "Unit-circle reasoning",
        "Law of sines/cosines",
        "Inverse functions",
        "Graphing",
        "Sum-to-product identities",
        "Double-angle and half-angle identities",
        "Auxiliary angle",
        "Periodic solutions",
    ),
    "Calculus": (
        "Limit evaluation",
        "Differentiation rules",
        "Optimization",
        "Integration techniques",
        "Series convergence tests",
        "Differential equation solving",
        "L'Hôpital's rule",
        "Implicit differentiation",
        "Taylor and Maclaurin expansion",
        "Related rates",
    ),
    "Probability & Statistics": (
        "Counting",
        "Complementary probability",
        "Conditional probability",
        "Distribution modeling",
        "Expected value",
        "Hypothesis testing",
        "Bayes' theorem",
        "Law of total probability",
        "Variance and standard deviation",
        "Confidence intervals",
    ),
    "Combinatorics": (
        "Pigeonhole principle",
        "Inclusion-exclusion",
        "Bijection",
        "Recurrence solving",
        "Generating functions",
        "Graph modeling",
        "Double counting",
        "Extremal principle",
        "Invariants and monovariants",
        "Probabilistic method",
    ),
    "Linear Algebra": (
        "Gaussian elimination",
        "Matrix decomposition",
        "Determinant methods",
        "Basis and rank analysis",
        "Eigenanalysis",
        "Linear transformation",
        "Cramer's rule",
        "Orthogonal projection",
        "Least squares",
        "Change of basis",
    ),
    "Proof & Logic": (
        "Direct proof",
        "Contradiction",
        "Induction",
        "Contrapositive",
        "Counterexample",
        "Set and quantifier manipulation",
        "Strong induction",
        "Well-ordering principle",
        "Constructive proof",
        "Proof by exhaustion",
    ),
}

ALL_TECHNIQUES: frozenset[str] = frozenset(
    technique
    for techniques in MATH_BRANCHES.values()
    for technique in techniques
)

# Preserve taxonomy order for deterministic prompts, forms, and tests.
TECHNIQUE_ORDER: dict[str, int] = {
    technique: index
    for index, technique in enumerate(
        technique
        for techniques in MATH_BRANCHES.values()
        for technique in techniques
    )
}

PROBLEM_STYLES: dict[str, str] = {
    "textbook": (
        "Textbook practice: direct application of one technique, scaffolded, "
        "similar to exercises at the end of a textbook section."
    ),
    "competition": (
        "Competition: multi-step, insight-driven, proof-oriented, with an "
        "olympiad or contest flavor rather than routine drill."
    ),
    "mixed": (
        "Mixed: choose the style that best fits each selected concept and label "
        "each generated problem as textbook or competition."
    ),
}

DIFFICULTIES: tuple[str, ...] = ("easy", "medium", "hard")

ALL_CONCEPTS: frozenset[str] = frozenset(
    concept
    for concepts in MATH_CONCEPT_GROUPS.values()
    for concept in concepts
)

# Preserve taxonomy order for deterministic prompts and tests.
CONCEPT_ORDER: dict[str, int] = {
    concept: index
    for index, concept in enumerate(
        concept
        for concepts in MATH_CONCEPT_GROUPS.values()
        for concept in concepts
    )
}
