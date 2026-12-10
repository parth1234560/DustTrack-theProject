# Amazon EFS for inspection photos: the backend writes and the AI pods read the
# same files, so the volume must be ReadWriteMany (EBS is single-node).
# Encrypted at rest; NFS reachable only from the EKS worker nodes.

resource "aws_security_group" "efs" {
  name        = "${var.name}-efs"
  description = "NFS from EKS worker nodes only"
  vpc_id      = var.vpc_id

  tags = { Name = "${var.name}-efs" }
}

resource "aws_vpc_security_group_ingress_rule" "nfs_from_nodes" {
  security_group_id            = aws_security_group.efs.id
  description                  = "NFS from EKS nodes"
  ip_protocol                  = "tcp"
  from_port                    = 2049
  to_port                      = 2049
  referenced_security_group_id = var.node_security_group_id
}

resource "aws_efs_file_system" "uploads" {
  creation_token   = "${var.name}-uploads"
  encrypted        = true
  kms_key_id       = var.kms_key_arn
  performance_mode = "generalPurpose"
  throughput_mode  = "elastic"

  lifecycle_policy {
    transition_to_ia = "AFTER_30_DAYS"
  }

  tags = { Name = "${var.name}-uploads" }
}

resource "aws_efs_mount_target" "uploads" {
  count = length(var.private_subnet_ids)

  file_system_id  = aws_efs_file_system.uploads.id
  subnet_id       = var.private_subnet_ids[count.index]
  security_groups = [aws_security_group.efs.id]
}
