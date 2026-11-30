"""ATPI self-supervised temporal representation learning (M9.4).

Extends ``cengine.learning.supervised.mlx_models._MLXBase`` with temporal encoders
(linear/PCA baseline, temporal autoencoder, compact causal TCN). Training stays within
eligible training partitions; every model is compared against a cheaper baseline.
"""
