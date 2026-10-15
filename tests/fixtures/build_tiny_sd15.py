"""Build random, untrained tensors locally for adapter mechanics tests only.

This is not a production model, downloaded checkpoint, or quality demonstration.
Run using the optional isolated Diffusers runtime and an explicit output folder.
"""
import json
from pathlib import Path
import sys

import torch
from diffusers import AutoencoderKL, DDIMScheduler, StableDiffusionPipeline, UNet2DConditionModel
from transformers import CLIPTextConfig, CLIPTextModel, CLIPTokenizer

root = Path(sys.argv[1])
root.mkdir(parents=True, exist_ok=True)
tokenizer_dir = root / "tokenizer-input"
tokenizer_dir.mkdir()
tokens = ["<|startoftext|>", "<|endoftext|>"]
tokens += [chr(value) for value in range(33, 127)] + [chr(value) + "</w>" for value in range(33, 127)]
(tokenizer_dir / "vocab.json").write_text(json.dumps({token: index for index, token in enumerate(tokens)}))
(tokenizer_dir / "merges.txt").write_text("#version: 0.2\n")
tokenizer = CLIPTokenizer(str(tokenizer_dir / "vocab.json"), str(tokenizer_dir / "merges.txt"), model_max_length=77)
torch.manual_seed(31415)
torch.set_num_threads(2)
text = CLIPTextModel(CLIPTextConfig(vocab_size=len(tokens), hidden_size=768, intermediate_size=768, num_hidden_layers=1,
                                   num_attention_heads=12, max_position_embeddings=77, bos_token_id=0, eos_token_id=1, pad_token_id=1))
unet = UNet2DConditionModel(sample_size=32, in_channels=4, out_channels=4, layers_per_block=1,
                           block_out_channels=(32, 64), down_block_types=("CrossAttnDownBlock2D", "DownBlock2D"),
                           up_block_types=("UpBlock2D", "CrossAttnUpBlock2D"), cross_attention_dim=768, norm_num_groups=32)
vae = AutoencoderKL(in_channels=3, out_channels=3, down_block_types=("DownEncoderBlock2D",) * 4,
                    up_block_types=("UpDecoderBlock2D",) * 4, block_out_channels=(32,) * 4,
                    layers_per_block=1, latent_channels=4, norm_num_groups=32, sample_size=256)
pipeline = StableDiffusionPipeline(vae=vae, text_encoder=text, tokenizer=tokenizer, unet=unet,
                                   scheduler=DDIMScheduler(num_train_timesteps=20, clip_sample=False), safety_checker=None,
                                   feature_extractor=None, requires_safety_checker=False)
pipeline.save_pretrained(str(root), safe_serialization=True)
(root / "FIXTURE.txt").write_text("RANDOM UNTRAINED LOCAL TEST TENSORS. NOT A TRAINED MODEL OR A QUALITY DEMONSTRATION.\n")
