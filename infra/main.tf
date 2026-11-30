# One small EC2 host for the demo: Docker, a fixed public IP, and a firewall that only
# opens HTTP/HTTPS to the world and SSH to a single address.
#
#   terraform init
#   terraform apply -var "ssh_cidr=$(curl -s https://checkip.amazonaws.com)/32"
#
# Secrets are deliberately NOT managed here: the .env file is created by hand on the host,
# so no API key or token ever enters Terraform state.

terraform {
  required_version = ">= 1.6"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

variable "region" {
  type    = string
  default = "eu-west-2"
}

variable "instance_type" {
  description = "2 GB of memory is the practical minimum: two ONNX models plus PostgreSQL."
  type        = string
  default     = "t3.small"
}

variable "ssh_cidr" {
  description = "The only address range allowed to reach SSH, e.g. 203.0.113.10/32."
  type        = string
  validation {
    condition     = can(cidrhost(var.ssh_cidr, 0)) && var.ssh_cidr != "0.0.0.0/0"
    error_message = "ssh_cidr must be a valid CIDR and must not be open to the whole internet."
  }
}

variable "public_key_path" {
  type    = string
  default = "~/.ssh/id_ed25519.pub"
}

variable "repo_url" {
  type    = string
  default = "https://github.com/bapinoko-sudo/property-portfolio-rag.git"
}

provider "aws" {
  region = var.region
  default_tags {
    tags = { Project = "property-portfolio-rag", ManagedBy = "terraform" }
  }
}

data "aws_vpc" "default" {
  default = true
}

data "aws_ami" "ubuntu" {
  most_recent = true
  owners      = ["099720109477"] # Canonical
  filter {
    name   = "name"
    values = ["ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-amd64-server-*"]
  }
}

resource "aws_key_pair" "deploy" {
  key_name_prefix = "property-portfolio-rag-"
  public_key      = file(pathexpand(var.public_key_path))
}

resource "aws_security_group" "web" {
  name_prefix = "property-portfolio-rag-"
  description = "HTTP and HTTPS from anywhere, SSH from one address"
  vpc_id      = data.aws_vpc.default.id

  ingress {
    description = "HTTP (redirects to HTTPS, and certificate issuance)"
    from_port   = 80
    to_port     = 80
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
  ingress {
    description = "HTTPS"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
  ingress {
    description = "SSH from the operator only"
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = [var.ssh_cidr]
  }
  egress {
    description = "Outbound: package installs, image pulls, the model API"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_instance" "app" {
  ami                    = data.aws_ami.ubuntu.id
  instance_type          = var.instance_type
  key_name               = aws_key_pair.deploy.key_name
  vpc_security_group_ids = [aws_security_group.web.id]

  metadata_options {
    http_tokens = "required" # IMDSv2 only
  }

  root_block_device {
    volume_type = "gp3"
    volume_size = 20
    encrypted   = true
  }

  user_data = <<-EOT
    #!/bin/bash
    set -euxo pipefail
    export DEBIAN_FRONTEND=noninteractive
    apt-get update
    apt-get install -y docker.io docker-compose-v2 git
    usermod -aG docker ubuntu
    # Swap gives the image build and model loading headroom on a 2 GB host.
    fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
    echo '/swapfile none swap sw 0 0' >> /etc/fstab
    git clone ${var.repo_url} /opt/property-portfolio-rag
    chown -R ubuntu:ubuntu /opt/property-portfolio-rag
  EOT

  # A newer Ubuntu image must not silently replace a running host.
  lifecycle {
    ignore_changes = [ami, user_data]
  }

  tags = { Name = "property-portfolio-rag" }
}

resource "aws_eip" "app" {
  instance = aws_instance.app.id
  domain   = "vpc"
}

output "public_ip" {
  value = aws_eip.app.public_ip
}

output "domain" {
  description = "A hostname that resolves to the IP, so Caddy can get a certificate without owning a domain."
  value       = "${replace(aws_eip.app.public_ip, ".", "-")}.sslip.io"
}

output "ssh" {
  value = "ssh ubuntu@${aws_eip.app.public_ip}"
}
