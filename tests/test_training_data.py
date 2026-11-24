import unittest

import torch

from shenban.asr.training.data import pad_labels


class TrainingLabelTests(unittest.TestCase):
    def test_decoder_start_is_removed_and_only_padding_is_ignored(self) -> None:
        labels = pad_labels((torch.tensor([1, 8, 2]), torch.tensor([1, 9, 10, 2])), decoder_start_token_id=1)
        self.assertEqual(labels.tolist(), [[8, 2, -100], [9, 10, 2]])
